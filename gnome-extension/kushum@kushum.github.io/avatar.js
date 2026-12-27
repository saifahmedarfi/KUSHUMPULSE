// Kushum's face, her effect layers and the animation engine.
//
// Kushum is drawn from pre-rendered expression frames (tools/make_character.py
// builds them from her character images: base face, half/closed eyes, happy
// squint, glances, ear poses, in-betweens and combinations). Frames are
// stacked St.Icons; switching one only toggles visibility, so textures are
// uploaded once.
//
// The floating avatar is a stack of independent layers:
//
//   1  glow       soft ambient light behind her
//   2  flames     elegant flames flickering behind her head
//   3  glitter    small sparkles twinkling and drifting around her
//   4  body       tail + face + transient effects (bounces and tilts apply here)
//   5  badge      "! N" with the real unread count
//
// Layers 1-5 sit in a "floater" that drifts continuously, so she never looks
// like a static icon. Timings come from animations.json (written next to the
// sprites by the character pipeline); built-in defaults cover photos set with
// `kushum set-photo`. All motion uses Clutter transitions and low-priority
// GLib timers; ambient motion stops when the cat is hidden, the session is
// idle, or animations are reduced/off.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Graphene from 'gi://Graphene';
import St from 'gi://St';
import {typeName} from './typeid.js';
import {freshPath} from './spritecache.js';

// Kushum's motion follows the companion's own Animations setting (full /
// reduced / off), not GNOME's global switch: with that switch off the shell
// shortens every transition to zero length (actor.ease() and the easing-state
// setters alike) unless the call says animationRequired, which would freeze her.
// Same parameters and callback semantics as actor.ease().
function ease(actor, params) {
    if (!actor)
        return;
    const {duration = 0, delay = 0, mode = Clutter.AnimationMode.EASE_OUT_QUAD, repeatCount = 0,
        autoReverse = false, onComplete = null, onStopped = null, ...props} = params;
    const names = Object.keys(props);
    for (const n of names)
        actor.remove_transition(n.replace(/_/g, '-'));
    actor.save_easing_state();
    actor.set_easing_mode(mode);
    // GNOME Shell wraps these two so they return 0 when its Animations switch is off;
    // animationRequired opts Kushum out of that, since her motion has its own setting
    actor.set_easing_duration(duration, {animationRequired: true});
    actor.set_easing_delay(delay, {animationRequired: true});
    actor.set(props);
    actor.restore_easing_state();
    const ts = names.map(n => actor.get_transition(n.replace(/_/g, '-'))).filter(t => t);
    for (const t of ts) {
        t.set_repeat_count(repeatCount);
        t.set_auto_reverse(autoReverse);
    }
    if (!onComplete && !onStopped)
        return;
    if (!ts.length) {
        // nothing to animate (value unchanged or zero length): report completion on the next idle,
        // never synchronously, so chained loops cannot recurse
        GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            onStopped?.(true);
            onComplete?.();
            return GLib.SOURCE_REMOVE;
        });
        return;
    }
    ts[0].connect('stopped', (_t, finished) => {
        onStopped?.(finished);
        if (finished)
            onComplete?.();
    });
}

export const FRAMES = ['base', 'blink_soft', 'blink_half', 'blink_deep', 'blink', 'sleep', 'happy_soft', 'happy',
    'look_left_soft', 'look_left', 'look_right_soft', 'look_right', 'ears_both_soft', 'ears_both',
    'ear_left_soft', 'ear_left', 'ear_right_soft', 'ear_right', 'blink_ear_right', 'happy_ears',
    'look_left_ears', 'look_right_ears'];

const rand = (a, b) => a + Math.random() * (b - a);
// stand-ins for frames a custom photo's sprites may not have
const FALLBACK = {blink_deep: 'blink', blink_ear_right: 'blink', happy_ears: 'happy',
    look_left_ears: 'look_left', look_right_ears: 'look_right'};
const IDLE_PAUSE_MS = 3 * 60 * 1000;      // stop ambient motion after 3 min without input

// Tail placement, in units of the head size. The tail image's base sits at
// (0.20, 0.95) of the image; that point is pinned behind the right cheek.
const TAIL = {size: 0.80, baseX: 0.20, baseY: 0.95, atX: 0.80, atY: 0.84};
// "! N" badge, upper left of the head
const BADGE = {x: -0.16, y: -0.02};
// flames behind the head: x/y of the flame's base centre, size, sprite
const FLAMES = [
    {x: 0.17, y: 0.36, s: 0.40, icon: 'flame_light', rot: -14},
    {x: 0.36, y: 0.20, s: 0.46, icon: 'flame_dark', rot: -5},
    {x: 0.62, y: 0.19, s: 0.48, icon: 'flame_light_b', rot: 6},
    {x: 0.83, y: 0.35, s: 0.40, icon: 'flame_light', rot: 15},
    {x: 0.50, y: 0.16, s: 0.36, icon: 'flame_light', rot: 0},
];

// How far the floating avatar's drawing reaches outside its size x size box
// (used to keep everything on screen).
export function overflowFor(size) {
    return {
        left: Math.ceil(size * -BADGE.x),
        right: Math.ceil(size * (TAIL.atX + TAIL.size * (0.94 - TAIL.baseX) - 1)),
        top: Math.ceil(size * 0.12),
        bottom: 0,
    };
}

function fileIcon(dir, name) {
    const path = `${dir}/${name}.png`;
    return dir && GLib.file_test(path, GLib.FileTest.EXISTS)
        ? Gio.FileIcon.new(Gio.File.new_for_path(freshPath(path))) : null;
}

// Built-in timings (used when the sprites folder has no animations.json)
const DEFAULT_ANIM = {
    states: {
        idle: {micro: {blink: 50, glance_left: 15, glance_right: 15, ear_twitch_left: 10, ear_twitch_right: 10},
            pause_ms: [3000, 7500]},
        working: {micro: {slow_blink: 60, glance_left: 20, glance_right: 20}, pause_ms: [4500, 9000]},
        sleepy: {micro: {sleepy_blink: 100}, pause_ms: [2600, 4800], rest_frame: 'blink_half'},
        sleeping: {micro: {sleep_breath: 100}, pause_ms: [4200, 5600], rest_frame: 'sleep'},
        notification: {micro: {perk: 100}, pause_ms: [5000, 8000], repeat: 4},
    },
    sequences: {
        blink: [['blink_half', 55], ['blink', 85], ['blink_half', 55], ['base', 0]],
        slow_blink: [['blink_half', 120], ['blink', 380], ['blink_half', 120], ['base', 0]],
        glance_left: [['look_left', 1100], ['base', 0]],
        glance_right: [['look_right', 1100], ['base', 0]],
        ear_twitch_left: [['ear_left', 150], ['base', 0]],
        ear_twitch_right: [['ear_right', 150], ['base', 0]],
        sleepy_blink: [['blink', 900], ['blink_half', 0]],
        sleep_breath: [['sleep', 0]],
        perk: [['ears_both', 420], ['base', 0]],
        attention: [['ears_both', 140], ['base', 90], ['ear_left', 130], ['base', 80], ['ear_right', 130], ['base', 0]],
        notification: [['ears_both', 600], ['base', 0]],
        happy: [['happy', 1500], ['base', 0]],
        celebrate: [['happy', 2600], ['base', 0]],
        curious: [['look_left', 500], ['base', 160], ['look_right', 500], ['ear_left', 160], ['base', 0]],
        wake_up: [['sleep', 300], ['blink_half', 300], ['blink', 120], ['blink_half', 160], ['ears_both', 300], ['base', 0]],
        fall_asleep: [['blink_half', 700], ['blink', 600], ['sleep', 0]],
    },
    transitions: {'sleeping->idle': 'wake_up', 'sleeping->working': 'wake_up', 'sleeping->notification': 'wake_up',
        'idle->sleeping': 'fall_asleep', 'working->sleeping': 'fall_asleep'},
    effects: {
        fire: {flicker_ms: [620, 1050], notify_boost: 1.25},
        glitter: {every_ms: [650, 1500], reduced_every_ms: [3500, 6500], burst: 10},
        glow: {breath_ms: 2600, opacity: [120, 185], notify_opacity: 235},
    },
};

function loadAnim(dir) {
    try {
        const [ok, bytes] = GLib.file_get_contents(`${dir}/animations.json`);
        if (ok) {
            const spec = JSON.parse(new TextDecoder().decode(bytes));
            if (spec?.sequences && spec?.states)
                return spec;
        }
    } catch (e) {
        // no script next to these sprites: use the defaults
    }
    return DEFAULT_ANIM;
}

export const CatAvatar = GObject.registerClass({GTypeName: typeName('KushumCatAvatar')},
class KushumCatAvatar extends St.Widget {
    // opts.floating: the desktop cat (all layers, tail, badge). opts.themeDir:
    // where the tail/effect images live (bundled with the extension).
    _init(size, spritesDir, opts = {}) {
        super._init({
            style_class: 'kushum-avatar', width: size, height: size,
            layout_manager: new Clutter.FixedLayout(),
            reactive: !!opts.floating,
        });
        this._size = size;
        this._floating = !!opts.floating;
        this._themeDir = opts.themeDir ?? spritesDir;
        this._frames = new Map();
        this._current = 'base';
        this.tail = null;
        this.alert = null;
        this.glow = null;
        this.flames = [];
        this.glitter = null;
        this.anim = loadAnim(spritesDir);

        const box = () => new St.Widget({width: size, height: size, layout_manager: new Clutter.FixedLayout()});
        this.floater = box();
        this.floater.set_pivot_point(0.5, 0.6);
        this.add_child(this.floater);

        if (this._floating) {
            // 1 glow
            const g = fileIcon(this._themeDir, 'glow');
            if (g) {
                const gs = Math.round(size * 1.75);
                this.glow = new St.Icon({gicon: g, icon_size: gs, opacity: 150});
                this.glow.set_position(Math.round(size / 2 - gs / 2), Math.round(size * 0.55 - gs / 2));
                this.glow.set_pivot_point(0.5, 0.5);
                this.floater.add_child(this.glow);
            }
            // 2 flames
            this.fireLayer = box();
            this.floater.add_child(this.fireLayer);
            for (const f of FLAMES) {
                const gi = fileIcon(this._themeDir, f.icon);
                if (!gi)
                    continue;
                const fs = Math.round(size * f.s);
                const fl = new St.Icon({gicon: gi, icon_size: fs, opacity: 220});
                // the flame's base (0.5, 0.9 of its image) sits at (x, y) of the head
                fl.set_position(Math.round(size * f.x - fs * 0.5), Math.round(size * f.y - fs * 0.9));
                fl.set_pivot_point(0.5, 0.9);
                fl.rotation_angle_z = f.rot;
                fl._rest = f.rot;
                this.fireLayer.add_child(fl);
                this.flames.push(fl);
            }
            // 3 glitter
            this.glitter = box();
            this.floater.add_child(this.glitter);
            this.glitterIcons = ['glitter', 'glitter', 'glitter_pink', 'glitter_dot']
                .map(n => fileIcon(this._themeDir, n)).filter(Boolean);
        }

        // fire sprinkles that pass behind the head (the rest go in front, in this.sparks)
        this.sparksBack = box();
        this.floater.add_child(this.sparksBack);

        // 4 body: tail, face, transient effects
        this.body = box();
        this.body.set_pivot_point(0.5, 0.5);
        this.floater.add_child(this.body);
        if (this._floating) {
            const gicon = fileIcon(this._themeDir, 'tail');
            if (gicon) {
                const ts = Math.round(size * TAIL.size);
                this.tail = new St.Icon({gicon, icon_size: ts, reactive: true, style_class: 'kushum-tail'});
                this.tail.set_position(Math.round(size * TAIL.atX - ts * TAIL.baseX),
                    Math.round(size * TAIL.atY - ts * TAIL.baseY));
                this.tail.set_pivot_point(TAIL.baseX, TAIL.baseY);
                this.body.add_child(this.tail);
            }
        }
        this._faceLayer = box();
        this._faceLayer.set_pivot_point(0.5, 0.58);
        this.body.add_child(this._faceLayer);
        this._loadFrames(spritesDir);
        // particles and 'z's (cleared whenever an animation restarts)
        this.fx = box();
        this.body.add_child(this.fx);
        // fire sprinkles (they outlive animation restarts)
        this.sparks = box();
        this.body.add_child(this.sparks);

        this.fireIcons = ['fire_white', 'fire_black', 'fire_white', 'fire_black', 'spark_white', 'spark_black']
            .map(n => ({gicon: fileIcon(this._themeDir, n), spark: n.startsWith('spark')})).filter(f => f.gicon);

        // 5 badge: "!" plus the unread count
        if (this._floating) {
            const fsz = Math.max(11, Math.round(size * 0.2));
            const h = Math.round(fsz * 1.55);
            this.alert = new St.BoxLayout({style_class: 'kushum-badge', reactive: true, visible: false,
                y_align: Clutter.ActorAlign.CENTER,
                style: `min-height: ${h}px; border-radius: ${Math.round(h / 2)}px; ` +
                    `padding: 0 ${Math.round(fsz * 0.42)}px;`});
            this._bang = new St.Label({text: '!', style_class: 'kushum-badge-bang',
                y_align: Clutter.ActorAlign.CENTER, style: `font-size: ${Math.round(fsz * 1.02)}px;`});
            this.alertCount = new St.Label({text: '', style_class: 'kushum-badge-count', visible: false,
                y_align: Clutter.ActorAlign.CENTER,
                style: `font-size: ${fsz}px; margin-left: ${Math.round(fsz * 0.2)}px;`});
            this.alert.add_child(this._bang);
            this.alert.add_child(this.alertCount);
            this.alert.set_position(Math.round(size * BADGE.x), Math.round(size * BADGE.y));
            this.alert.set_pivot_point(0.5, 0.5);
            this.floater.add_child(this.alert);
        }
    }

    _loadFrames(dir) {
        for (const icon of this._frames.values())
            icon.destroy();
        this._frames.clear();
        const haveBase = dir && GLib.file_test(`${dir}/base.png`, GLib.FileTest.EXISTS);
        for (const name of FRAMES) {
            let gicon;
            const path = `${dir}/${name}.png`;
            if (haveBase && GLib.file_test(path, GLib.FileTest.EXISTS))
                gicon = Gio.FileIcon.new(Gio.File.new_for_path(freshPath(path)));
            else if (haveBase)
                continue;    // optional frame: setFrame falls back to base
            else
                gicon = Gio.ThemedIcon.new('face-smile-big-symbolic'); // pictures missing: graceful fallback
            const icon = new St.Icon({gicon, icon_size: this._size, visible: name === 'base'});
            if (!haveBase)
                icon.add_style_class_name('kushum-avatar-fallback');
            this._faceLayer.add_child(icon);
            this._frames.set(name, icon);
            if (!haveBase)
                break;
        }
        this._current = 'base';
    }

    reload(dir) {
        this.anim = loadAnim(dir);
        this._loadFrames(dir);
    }

    get size() {
        return this._size;
    }

    setFrame(name) {
        if (!this._frames.has(name))
            name = FALLBACK[name] && this._frames.has(FALLBACK[name]) ? FALLBACK[name]
                : name.endsWith('_soft') ? this._current : 'base';
        if (name === this._current || !this._frames.has(name))
            return;
        this._frames.get(name).show();
        this._frames.get(this._current)?.hide();
        this._current = name;
    }

    get frame() {
        return this._current;
    }

    // the "!" badge: pops in, shrinks away. count > 0 shows the unread number.
    setAlert(on, animate = true, count = 0) {
        const a = this.alert;
        if (!a)
            return;
        this._setCount(on ? count : 0, animate && on === a._wanted);
        if (on === a._wanted)
            return;
        a._wanted = on;
        a.remove_all_transitions();
        if (!animate || !this.mapped) {
            a.set({visible: on, opacity: 255, scale_x: 1, scale_y: 1});
            return;
        }
        if (on) {
            a.set({visible: true, opacity: 0, scale_x: 0.3, scale_y: 0.3});
            ease(a, {opacity: 255, scale_x: 1, scale_y: 1, duration: 320, mode: Clutter.AnimationMode.EASE_OUT_BACK});
        } else {
            ease(a, {opacity: 0, scale_x: 0.5, scale_y: 0.5, duration: 200, mode: Clutter.AnimationMode.EASE_IN_QUAD,
                onComplete: () => a.hide()});
        }
    }

    _setCount(count, bump) {
        const c = this.alertCount;
        if (!c)
            return;
        if (count <= 0) {
            c.hide();
            c._count = 0;
            return;
        }
        const changed = c._count !== count;
        c._count = count;
        c.text = count > 99 ? '99+' : String(count);
        c.show();
        if (bump && changed)
            this.pulseBadge();
    }

    pulseBadge() {
        const a = this.alert;
        if (!a || !a.visible || !this.mapped)
            return;
        a.remove_transition('scale-x');
        a.remove_transition('scale-y');
        a.set({scale_x: 1.35, scale_y: 1.35});
        ease(a, {scale_x: 1, scale_y: 1, duration: 420, mode: Clutter.AnimationMode.EASE_OUT_ELASTIC});
    }

    get badgeCount() {
        return this.alertCount?.visible ? this.alertCount._count : 0;
    }

    get alertShown() {
        return !!this.alert?._wanted;
    }
});

const TRANSIENT = new Set(['attention', 'happy', 'celebrate', 'curious', 'wake_up']);
const PERSISTENT = {idle: 'idle', working: 'working', notification: 'notification', sleep: 'sleeping',
    sleeping: 'sleeping', sleepy: 'sleepy'};

export class Animator {
    constructor(avatar, level = 'full') {
        this._avatar = avatar;
        this._level = level;
        this._base = 'idle';
        this._timers = new Set();
        this._fxTimers = new Set();
        this._ambientTimers = new Set();
        this._transient = false;
        this._tailRest = 0;
        this._ambientOn = false;
        this._userIdle = false;
        this._idleWatch = 0;
        this._activeWatch = 0;
        this._mappedId = avatar.connect('notify::mapped', () => {
            if (avatar.mapped) {
                this._restartLoop();
                this._syncAmbient();
            } else {
                this._stopAll();
                this._stopAmbient();
            }
        });
        if (avatar.floater && avatar.glow) {
            const mon = global.backend.get_core_idle_monitor();
            this._idleWatch = mon.add_idle_watch(IDLE_PAUSE_MS, () => {
                this._userIdle = true;
                this._syncAmbient();
                this._activeWatch = mon.add_user_active_watch(() => {
                    this._activeWatch = 0;
                    this._userIdle = false;
                    this._syncAmbient();
                });
            });
        }
    }

    destroy() {
        this._stopAll();
        this._stopAmbient();
        for (const id of this._fxTimers)
            GLib.source_remove(id);
        this._fxTimers.clear();
        const mon = global.backend.get_core_idle_monitor();
        if (this._idleWatch)
            mon.remove_watch(this._idleWatch);
        if (this._activeWatch)
            mon.remove_watch(this._activeWatch);
        this._idleWatch = this._activeWatch = 0;
        if (this._mappedId) {
            this._avatar.disconnect(this._mappedId);
            this._mappedId = 0;
        }
        this._avatar = null;
    }

    setLevel(level) {
        if (level === this._level)
            return;
        this._level = level;
        this._restartLoop();
        this._stopAmbient();
        this._syncAmbient();
    }

    get mood() {
        return this._base === 'sleeping' ? 'sleep' : this._base;
    }

    get _anim() {
        return this._avatar?.anim ?? DEFAULT_ANIM;
    }

    _seq(name) {
        return this._anim.sequences?.[name] ?? DEFAULT_ANIM.sequences[name] ?? null;
    }

    _state(name) {
        return this._anim.states?.[name] ?? DEFAULT_ANIM.states[name] ?? DEFAULT_ANIM.states.idle;
    }

    _effect(name) {
        return this._anim.effects?.[name] ?? DEFAULT_ANIM.effects[name];
    }

    // persistent moods: idle | working | notification | sleepy | sleep. Transient ones play once.
    setMood(mood) {
        if (!this._avatar)
            return;
        if (TRANSIENT.has(mood)) {
            this.play(mood);
            return;
        }
        const next = PERSISTENT[mood] ?? 'idle';
        if (next === this._base && this._loopRunning)
            return;
        const prev = this._base;
        this._base = next;
        this._syncAmbient();
        if (this._transient)
            return;
        const via = this._anim.transitions?.[`${prev}->${next}`];
        if (via && this._avatar.mapped && this._level !== 'off' && this._seq(via)) {
            this._stopAll();
            this._transient = true;
            this._sequence(this._seq(via), () => {
                this._transient = false;
                this._restartLoop();
            });
            return;
        }
        this._restartLoop();
    }

    play(mood) {
        if (!this._avatar || !this._avatar.mapped)
            return;
        this._stopAll();
        this._transient = true;
        const done = () => {
            this._transient = false;
            this._restartLoop();
        };
        if (this._level === 'off') {
            if (mood === 'happy' || mood === 'celebrate')
                this._sequence([['happy', 1400], ['base', 0]], done);
            else
                done();
            return;
        }
        const steps = this._seq(mood);
        switch (mood) {
        case 'attention':
            // a notification: eyes open, ears perk, the fire flares, glitter bursts, the badge pulses
            this._sequence(this._seq('notification') ?? steps, () => this._sequence(steps ?? [], done));
            this._bounce(2);
            this._swish(3, 18, 170);
            this._pop();
            this.sprinkleFire(12);
            this._fxAfter(900, () => this.sprinkleFire(10));
            this._fxAfter(1900, () => this.sprinkleFire(8));
            this.glitterBurst(8);
            this.boost(3800);
            this._avatar.pulseBadge();
            break;
        case 'happy':
            this._sequence(steps, done);
            this._bounce(1);
            this._swish(2, 14, 220);
            this._particles(6, ['✦', '♥', '✧']);
            this.glitterBurst(6);
            break;
        case 'celebrate':
            this._sequence(steps, done);
            this._bounce(3);
            this._swish(4, 18, 160);
            this._particles(12, ['✦', '♥', '✧', '★', '♥']);
            this.sprinkleFire(10);
            this.boost(2600);
            this._wiggle(3);
            break;
        case 'curious':
            this._sequence(steps, done);
            this._tilt(7, 900);
            this._swish(1, 10, 380);
            break;
        case 'wake_up':
            this._sequence(steps, done);
            this._stretch();
            break;
        default:
            done();
        }
    }

    // clicked/poked: sleeping Kushum wakes up for a moment, awake Kushum gets curious
    poke() {
        if (!this._avatar || this._transient)
            return;
        if (this._base === 'sleeping')
            this.play('wake_up');
        else
            this.play('curious');
    }

    // -- loops ---------------------------------------------------------------
    _restartLoop() {
        this._stopAll();
        if (!this._avatar || !this._avatar.mapped)
            return;
        this._loopRunning = true;
        const st = this._state(this._base);
        const rest = st.rest_frame ?? 'base';
        this._avatar.setFrame(rest);
        if (this._base === 'sleeping') {
            this._setTailRest(-14);
            if (this._level !== 'off')
                this._after(rand(600, 1500), () => this._sleepTick());
            return;
        }
        this._setTailRest(this._base === 'sleepy' ? -8 : 0);
        if (this._level === 'off')
            return;
        this._repeats = 0;
        const [lo, hi] = st.pause_ms ?? [3000, 7000];
        this._after(this._base === 'notification' ? 400 : rand(lo * 0.5, hi * 0.6), () => this._microTick());
        if (this._avatar.tail)
            this._after(rand(900, 2500), () => this._tailTick());
    }

    _pickMicro(st) {
        const entries = Object.entries(st.micro ?? {blink: 1});
        let total = 0;
        for (const [, w] of entries)
            total += w;
        let r = Math.random() * total;
        for (const [name, w] of entries) {
            r -= w;
            if (r <= 0)
                return name;
        }
        return entries[0][0];
    }

    _microTick() {
        const st = this._state(this._base);
        const full = this._level === 'full';
        const name = this._pickMicro(st);
        const steps = this._seq(name);
        const rest = st.rest_frame ?? 'base';
        if (steps)
            this._sequence(steps, () => this._avatar?.setFrame(rest));
        if (this._base === 'notification') {
            this._bounce(1, 5);
            this._swish(2, 14, 200);
            this._repeats++;
            const eager = this._repeats <= (st.repeat ?? 4);
            this.sprinkleFire(eager ? 9 : 6);
            this.glitterBurst(eager ? 5 : 3);
            this._avatar.pulseBadge();
            if (!eager) {
                // a few lively nudges first, then a calmer one every so often until it's answered
                this._after(full ? rand(14000, 20000) : rand(22000, 30000), () => this._microTick());
                return;
            }
        } else if (full && Math.random() < 0.25 && this._base !== 'sleepy') {
            this._breathe(1.03, 1300, 1500);
        }
        const [lo, hi] = st.pause_ms ?? [3000, 7000];
        this._after(full ? rand(lo, hi) : rand(lo * 1.6, hi * 1.8), () => this._microTick());
    }

    _tailTick() {
        const full = this._level === 'full';
        const calm = this._base === 'sleepy' || this._base === 'working';
        this._swish(full && !calm ? Math.ceil(rand(0.01, 2)) : 1, rand(9, full && !calm ? 16 : 9), rand(380, 560));
        this._after(full ? rand(2600, 6500) * (calm ? 1.6 : 1) : rand(9000, 16000), () => this._tailTick());
    }

    _sleepTick() {
        if (this._level === 'full')
            this._breathe(1.025, 2400, 2600);
        this._zzz();
        const [lo, hi] = this._state('sleeping').pause_ms ?? [4200, 5600];
        this._after(rand(lo, hi), () => this._sleepTick());
    }

    // -- ambient layers: float, glow, flames, glitter -------------------------
    _syncAmbient() {
        const av = this._avatar;
        if (!av || !av.glow)
            return;
        const want = av.mapped && this._level !== 'off' && !this._userIdle;
        if (want && !this._ambientOn)
            this._startAmbient();
        else if (!want && this._ambientOn)
            this._stopAmbient();
        this._applyAmbientMood();
    }

    _applyAmbientMood() {
        const av = this._avatar;
        if (!av?.glow)
            return;
        const sleeping = this._base === 'sleeping';
        const sleepy = this._base === 'sleepy';
        const o = this._effect('glow').opacity ?? [120, 185];
        ease(av.fireLayer, {opacity: sleeping ? 0 : sleepy ? 120 : 255, duration: 900,
            mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD});
        ease(av.glitter, {opacity: sleeping ? 60 : 255, duration: 900, mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD});
        if (!this._ambientOn)
            av.glow.opacity = sleeping ? Math.round(o[0] * 0.6) : o[0];
    }

    _startAmbient() {
        const av = this._avatar;
        this._ambientOn = true;
        const full = this._level === 'full';
        // continuous float: every cycle picks a slightly different height, drift and sway
        const floatCycle = () => {
            if (!this._ambientOn || !this._avatar)
                return;
            const h = av.size * (full ? rand(0.035, 0.055) : 0.025);
            const dx = full ? av.size * rand(-0.012, 0.012) : 0;
            const rot = full ? rand(-1.6, 1.6) : 0;
            const d = (full ? rand(1700, 2300) : 2600) * (this._base === 'sleeping' ? 1.4 : 1);
            ease(av.floater, {translation_y: -h, translation_x: dx, rotation_angle_z: rot, duration: d,
                mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
                onComplete: () => {
                    if (!this._ambientOn)
                        return;
                    ease(av.floater, {translation_y: 0, translation_x: -dx * 0.4, rotation_angle_z: -rot * 0.5,
                        duration: d * rand(0.9, 1.1), mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
                        onComplete: () => this._ambientAfter(16, floatCycle)});
                }});
        };
        floatCycle();
        // glow breathing
        const g = this._effect('glow');
        const [o0, o1] = g.opacity ?? [120, 185];
        av.glow.opacity = o0;
        if (full) {
            ease(av.glow, {opacity: o1, scale_x: 1.06, scale_y: 1.06, duration: g.breath_ms ?? 2600,
                mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, repeatCount: -1, autoReverse: true});
        }
        // flames flicker, each at its own pace
        const [f0, f1] = this._effect('fire').flicker_ms ?? [620, 1050];
        for (const fl of av.flames) {
            fl.set({scale_x: 1, scale_y: 1, opacity: 220});
            if (!full)
                continue;
            ease(fl, {scale_y: rand(1.08, 1.16), scale_x: rand(0.92, 0.97), duration: rand(f0, f1),
                mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, repeatCount: -1, autoReverse: true});
            ease(fl, {rotation_angle_z: fl._rest + rand(-5, 5), duration: rand(f0 * 1.3, f1 * 1.5),
                mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, repeatCount: -1, autoReverse: true});
            ease(fl, {opacity: rand(170, 200), duration: rand(f0 * 0.7, f1 * 0.8),
                mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD, repeatCount: -1, autoReverse: true});
        }
        // glitter twinkles now and then
        const gl = this._effect('glitter');
        const every = full ? gl.every_ms ?? [650, 1500] : gl.reduced_every_ms ?? [3500, 6500];
        const tick = () => {
            if (this._base !== 'sleeping')
                this._twinkle(Math.random() < 0.15);
            this._ambientAfter(rand(every[0], every[1]), tick);
        };
        this._ambientAfter(rand(200, 800), tick);
    }

    _stopAmbient() {
        this._ambientOn = false;
        for (const id of this._ambientTimers)
            GLib.source_remove(id);
        this._ambientTimers.clear();
        const av = this._avatar;
        if (!av?.floater)
            return;
        av.floater.remove_all_transitions();
        av.floater.set({translation_x: 0, translation_y: 0, rotation_angle_z: 0});
        if (av.glow) {
            av.glow.remove_all_transitions();
            av.glow.set({scale_x: 1, scale_y: 1});
        }
        for (const fl of av.flames) {
            fl.remove_all_transitions();
            fl.set({scale_x: 1, scale_y: 1, opacity: 220, rotation_angle_z: fl._rest});
        }
        if (av.glitter) {
            for (const c of av.glitter.get_children()) {
                c.remove_all_transitions();
                c.destroy();
            }
        }
    }

    _ambientAfter(ms, fn) {
        const id = GLib.timeout_add(GLib.PRIORITY_LOW, Math.round(ms), () => {
            this._ambientTimers.delete(id);
            if (this._avatar && this._ambientOn)
                fn();
            return GLib.SOURCE_REMOVE;
        });
        this._ambientTimers.add(id);
    }

    // one sparkle appears around her, twinkles, drifts up and fades
    _twinkle(bright = false) {
        const av = this._avatar;
        if (!av?.glitter || !av.glitterIcons.length || av.glitter.get_n_children() > 14)
            return;
        const size = av.size;
        const gicon = av.glitterIcons[Math.floor(Math.random() * av.glitterIcons.length)];
        const ps = Math.round(size * (bright ? rand(0.2, 0.26) : rand(0.09, 0.16)));
        const p = new St.Icon({gicon, icon_size: ps});
        av.glitter.add_child(p);
        const ang = rand(0, Math.PI * 2);
        const r = rand(0.52, 0.74);
        p.set_position(Math.round(size / 2 + Math.cos(ang) * size * r - ps / 2),
            Math.round(size * 0.5 + Math.sin(ang) * size * r * 0.85 - ps / 2));
        p.set_pivot_point(0.5, 0.5);
        p.set({opacity: 0, scale_x: 0.2, scale_y: 0.2, rotation_angle_z: rand(-30, 30)});
        const life = rand(900, 1500);
        ease(p, {opacity: bright ? 255 : 230, scale_x: 1, scale_y: 1, rotation_angle_z: rand(-60, 60),
            duration: life * 0.45, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => ease(p, {opacity: 0, scale_x: 0.3, scale_y: 0.3,
                translation_y: -size * rand(0.06, 0.16), duration: life * 0.55,
                mode: Clutter.AnimationMode.EASE_IN_QUAD, onComplete: () => p.destroy()})});
    }

    glitterBurst(n) {
        if (!this._avatar?.glitter || this._level === 'off')
            return;
        for (let i = 0; i < n; i++)
            this._fxAfter(i * rand(40, 110), () => this._twinkle(i % 3 === 0));
    }

    // brighter glow and taller flames for a moment (a notification just arrived)
    boost(ms = 3000) {
        const av = this._avatar;
        if (!av?.glow || this._level === 'off')
            return;
        const k = this._effect('fire').notify_boost ?? 1.25;
        const g = this._effect('glow');
        av.fireLayer.remove_transition('opacity');
        av.fireLayer.opacity = 255;
        av.fireLayer.set_pivot_point(0.5, 0.4);
        ease(av.fireLayer, {scale_x: k, scale_y: k, duration: 260, mode: Clutter.AnimationMode.EASE_OUT_BACK});
        av.glow.remove_transition('opacity');
        ease(av.glow, {opacity: g.notify_opacity ?? 235, duration: 260, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        this.glitterBurst(this._effect('glitter').burst ?? 10);
        this._fxAfter(ms, () => {
            ease(av.fireLayer, {scale_x: 1, scale_y: 1, duration: 900, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE});
            const o = g.opacity ?? [120, 185];
            ease(av.glow, {opacity: o[0], duration: 900, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
                onComplete: () => {
                    if (this._ambientOn && this._level === 'full' && this._avatar) {
                        ease(av.glow, {opacity: o[1], duration: g.breath_ms ?? 2600,
                            mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, repeatCount: -1, autoReverse: true});
                    }
                }});
            this._applyAmbientMood();
        });
    }

    // -- primitives --------------------------------------------------------
    _after(ms, fn) {
        const id = GLib.timeout_add(GLib.PRIORITY_LOW, Math.round(ms), () => {
            this._timers.delete(id);
            if (this._avatar)
                fn();
            return GLib.SOURCE_REMOVE;
        });
        this._timers.add(id);
        return id;
    }

    // timers for effects that must survive _stopAll (fire sprinkles, bursts)
    _fxAfter(ms, fn) {
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, Math.round(ms), () => {
            this._fxTimers.delete(id);
            if (this._avatar)
                fn();
            return GLib.SOURCE_REMOVE;
        });
        this._fxTimers.add(id);
    }

    _stopAll() {
        this._loopRunning = false;
        for (const id of this._timers)
            GLib.source_remove(id);
        this._timers.clear();
        const a = this._avatar;
        if (a) {
            const b = a.body;
            b.remove_all_transitions();
            b.set({scale_x: 1, scale_y: 1, translation_y: 0, rotation_angle_z: 0});
            if (a.tail) {
                a.tail.remove_all_transitions();
                a.tail.rotation_angle_z = this._tailRest;
            }
            if (a._faceLayer) {
                a._faceLayer.remove_all_transitions();
                a._faceLayer.set_scale(1, 1);
            }
            for (const c of a.fx.get_children()) {
                c.remove_all_transitions();
                c.destroy();
            }
        }
    }

    _sequence(steps, done) {
        const run = i => {
            if (!this._avatar)
                return;
            if (i >= steps.length) {
                done?.();
                return;
            }
            const [frame, ms] = steps[i];
            this._avatar.setFrame(frame);
            if (ms > 0)
                this._after(ms, () => run(i + 1));
            else
                run(i + 1);
        };
        run(0);
    }

    _pop() {
        const f = this._avatar?._faceLayer;
        if (!f || this._level === 'off')
            return;
        const k = this._level === 'full' ? 1.16 : 1.08;
        ease(f, {
            scale_x: k, scale_y: k, duration: 180, mode: Clutter.AnimationMode.EASE_OUT_BACK,
            onComplete: () => ease(f, {scale_x: 1, scale_y: 1, duration: 520, mode: Clutter.AnimationMode.EASE_OUT_ELASTIC}),
        });
    }

    _breathe(scale, up, down) {
        const b = this._avatar.body;
        ease(b, {
            scale_x: scale, scale_y: scale, duration: up, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
            onComplete: () => ease(b, {scale_x: 1, scale_y: 1, duration: down, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE}),
        });
    }

    // waking up: a little stretch (taller, then settle)
    _stretch() {
        if (this._level !== 'full')
            return;
        const b = this._avatar.body;
        ease(b, {scale_y: 1.08, scale_x: 0.96, duration: 420, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => ease(b, {scale_y: 1, scale_x: 1, duration: 520, mode: Clutter.AnimationMode.EASE_OUT_BACK})});
    }

    _setTailRest(deg) {
        this._tailRest = deg;
        const t = this._avatar?.tail;
        if (!t)
            return;
        if (this._level === 'off' || !this._avatar.mapped)
            t.rotation_angle_z = deg;
        else
            ease(t, {rotation_angle_z: deg, duration: 900, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE});
    }

    // tail swish: a few damped swings around the resting angle
    _swish(times, amp, dur) {
        const t = this._avatar?.tail;
        if (!t || this._level === 'off')
            return;
        const total = times * 2;
        const step = (n, dir) => {
            if (!this._avatar)
                return;
            if (n <= 0) {
                ease(t, {rotation_angle_z: this._tailRest, duration: dur, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE});
                return;
            }
            const damp = 0.45 + 0.55 * (n / total);
            ease(t, {rotation_angle_z: this._tailRest + amp * dir * damp, duration: dur,
                mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, onComplete: () => step(n - 1, -dir)});
        };
        step(total, Math.random() < 0.5 ? 1 : -1);
    }

    _bounce(times, height = null) {
        if (this._level !== 'full')
            return;
        const b = this._avatar.body;
        const h = height ?? Math.max(8, Math.round(this._avatar.size * 0.1));
        const once = n => {
            if (n <= 0 || !this._avatar)
                return;
            ease(b, {
                translation_y: -h, duration: 160, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                onComplete: () => ease(b, {
                    translation_y: 0, duration: 380, mode: Clutter.AnimationMode.EASE_OUT_BOUNCE,
                    onComplete: () => once(n - 1),
                }),
            });
        };
        once(times);
    }

    _tilt(deg, hold) {
        if (this._level !== 'full')
            return;
        const b = this._avatar.body;
        ease(b, {
            rotation_angle_z: deg, duration: 260, mode: Clutter.AnimationMode.EASE_OUT_BACK,
            onComplete: () => this._after(hold, () => ease(b, {rotation_angle_z: 0, duration: 300,
                mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD})),
        });
    }

    _wiggle(times) {
        if (this._level !== 'full')
            return;
        const b = this._avatar.body;
        const step = (n, dir) => {
            if (n <= 0 || !this._avatar) {
                ease(b, {rotation_angle_z: 0, duration: 120, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
                return;
            }
            ease(b, {rotation_angle_z: 8 * dir, duration: 120, mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD,
                onComplete: () => step(n - 1, -dir)});
        };
        step(times * 2, 1);
    }

    // Cute black-and-white flames (and a few sparkles) pop up all around the
    // head, flicker, drift upwards and fade.
    sprinkleFire(n) {
        const av = this._avatar;
        if (!av || !av.mapped || this._level === 'off' || !av.fireIcons.length)
            return;
        this._sprinkleCount = (this._sprinkleCount ?? 0) + 1;
        const full = this._level === 'full';
        const count = full ? n : Math.ceil(n / 2);
        const size = av.size;
        const offset = Math.floor(Math.random() * 2);
        for (let i = 0; i < count; i++) {
            this._fxAfter(i * rand(45, 95), () => {
                const {gicon, spark} = av.fireIcons[(i + offset) % av.fireIcons.length];
                const ps = Math.round(size * (spark ? rand(0.2, 0.28) : rand(0.36, 0.5)));
                const p = new St.Icon({gicon, icon_size: ps});
                // every third flame passes behind the head, the others in front of it
                const layer = (!spark && i % 3 === 1 && av.sparksBack) ? av.sparksBack : av.sparks;
                layer.add_child(p);
                // a ring over the top and both sides of the head, a little outside it
                const ang = -Math.PI / 2 + ((i / count) * 2 - 1) * Math.PI * 0.78 + rand(-0.18, 0.18);
                const r = layer === av.sparks ? rand(0.6, 0.76) : rand(0.38, 0.5);
                const x0 = size / 2 + Math.cos(ang) * size * r - ps / 2;
                const y0 = size * 0.56 + Math.sin(ang) * size * r - ps * 0.8;
                p.set_position(Math.round(x0), Math.round(y0));
                p.set_pivot_point(0.5, 0.9);
                p.set({opacity: 0, scale_x: 0.2, scale_y: 0.2});
                ease(p, {
                    opacity: 255, scale_x: 1, scale_y: 1, duration: 260, mode: Clutter.AnimationMode.EASE_OUT_BACK,
                    onComplete: () => ease(p, {
                        // hover for a moment, then drift up and fade
                        scale_x: 1.06, scale_y: 0.94, duration: rand(380, 560), mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
                        onComplete: () => ease(p, {
                            translation_y: -size * (full ? rand(0.34, 0.6) : 0.22),
                            translation_x: Math.cos(ang) * size * rand(0.08, 0.2),
                            opacity: 0, scale_x: 0.55, scale_y: 0.55,
                            duration: rand(1300, 1900), mode: Clutter.AnimationMode.EASE_IN_QUAD,
                            onComplete: () => p.destroy(),
                        }),
                    }),
                });
                if (full) {
                    // flicker: sway like a little flame
                    ease(p, {rotation_angle_z: rand(8, 14) * (Math.random() < 0.5 ? -1 : 1), duration: 180,
                        mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, repeatCount: 9, autoReverse: true});
                }
            });
        }
    }

    _particles(n, glyphs) {
        if (this._level !== 'full')
            return;
        const size = this._avatar.size;
        for (let i = 0; i < n; i++) {
            const p = new St.Label({text: glyphs[i % glyphs.length],
                style_class: i % 2 ? 'kushum-particle kushum-particle-dark' : 'kushum-particle'});
            p.style = `font-size: ${Math.round(size * rand(0.16, 0.24))}px;`;
            this._avatar.fx.add_child(p);
            const ang = (Math.PI * 2 * i) / n + rand(-0.3, 0.3);
            p.set_position(size / 2 - 6, size / 2 - 8);
            p.opacity = 0;
            ease(p, {
                opacity: 255, duration: 120, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                onComplete: () => ease(p, {
                    translation_x: Math.cos(ang) * size * rand(0.7, 1.0),
                    translation_y: Math.sin(ang) * size * rand(0.7, 1.0) - size * 0.2,
                    opacity: 0, duration: rand(900, 1300), mode: Clutter.AnimationMode.EASE_OUT_CUBIC,
                    onComplete: () => p.destroy(),
                }),
            });
        }
    }

    _zzz() {
        const size = this._avatar.size;
        const z = new St.Label({text: 'z', style_class: 'kushum-zzz'});
        z.style = `font-size: ${Math.round(size * 0.22)}px;`;
        this._avatar.fx.add_child(z);
        z.set_position(size * 0.74, size * 0.02);
        z.opacity = 0;
        if (this._level !== 'full') {
            z.opacity = 200;
            this._after(2500, () => z.destroy());
            return;
        }
        ease(z, {opacity: 230, duration: 400, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        ease(z, {
            translation_y: -size * 0.4, translation_x: size * 0.12, duration: 2600,
            mode: Clutter.AnimationMode.EASE_OUT_SINE,
            onComplete: () => ease(z, {opacity: 0, duration: 400, onComplete: () => z.destroy()}),
        });
    }
}
