// Kushum's face, tail and the animation engine.
//
// Frames are pre-rendered from the real photo (blink, happy ^ ^, sleep,
// ear twitches, glances), cut out of the backdrop so only the head floats,
// and stacked as St.Icons; switching a frame only toggles visibility, so
// textures are uploaded once. The floating avatar also carries Kushum's tail
// (a child placed outside the head box, so it follows every bounce and
// tilt) and the glass "!" bubble. Motion uses short Clutter transitions
// fired by randomised GLib timers: between micro-animations nothing is
// redrawn, so idle CPU/GPU use stays low.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Graphene from 'gi://Graphene';
import St from 'gi://St';

export const FRAMES = ['base', 'blink_half', 'blink', 'happy', 'sleep', 'ear_left', 'ear_right',
    'ears_both', 'look_left', 'look_right'];

const rand = (a, b) => a + Math.random() * (b - a);

// Tail placement, in units of the head size. The tail image's base sits at
// (0.20, 0.95) of the image; that point is pinned behind the right cheek.
const TAIL = {size: 0.80, baseX: 0.20, baseY: 0.95, atX: 0.80, atY: 0.84};
// Glass "!" bubble, upper left of the head (its pointer aims at the face).
const ALERT = {size: 0.44, x: -0.35, y: -0.03};

// How far the floating avatar's drawing reaches outside its size x size box
// (used to keep everything on screen).
export function overflowFor(size) {
    return {
        left: Math.ceil(size * -ALERT.x),
        right: Math.ceil(size * (TAIL.atX + TAIL.size * (0.94 - TAIL.baseX) - 1)),
        top: Math.ceil(size * 0.08),
        bottom: 0,
    };
}

function fileIcon(dir, name) {
    const path = `${dir}/${name}.png`;
    return dir && GLib.file_test(path, GLib.FileTest.EXISTS)
        ? Gio.FileIcon.new(Gio.File.new_for_path(path)) : null;
}

export const CatAvatar = GObject.registerClass(
class KushumCatAvatar extends St.Widget {
    // opts.floating: add tail + "!" bubble (the desktop cat). opts.themeDir:
    // where tail/fire/alert images live (bundled with the extension).
    _init(size, spritesDir, opts = {}) {
        super._init({
            style_class: 'kushum-avatar', width: size, height: size,
            layout_manager: new Clutter.FixedLayout(),
            pivot_point: new Graphene.Point({x: 0.5, y: 0.5}),
            reactive: !!opts.floating,
        });
        this._size = size;
        this._themeDir = opts.themeDir ?? spritesDir;
        this._frames = new Map();
        this._current = 'base';
        this.tail = null;
        this.alert = null;
        this.alertCount = null;

        if (opts.floating) {
            const gicon = fileIcon(this._themeDir, 'tail');
            if (gicon) {
                const ts = Math.round(size * TAIL.size);
                this.tail = new St.Icon({gicon, icon_size: ts, reactive: true, style_class: 'kushum-tail'});
                this.tail.set_position(Math.round(size * TAIL.atX - ts * TAIL.baseX),
                    Math.round(size * TAIL.atY - ts * TAIL.baseY));
                this.tail.set_pivot_point(TAIL.baseX, TAIL.baseY);
                this.add_child(this.tail);
            }
        }
        this._faceLayer = new St.Widget({width: size, height: size, layout_manager: new Clutter.FixedLayout()});
        this.add_child(this._faceLayer);
        this._loadFrames(spritesDir);
        // overlay for particles and 'z's (cleared whenever an animation restarts)
        this.fx = new St.Widget({width: size, height: size, layout_manager: new Clutter.FixedLayout()});
        this.add_child(this.fx);
        // overlay for fire sprinkles (they outlive animation restarts)
        this.sparks = new St.Widget({width: size, height: size, layout_manager: new Clutter.FixedLayout()});
        this.add_child(this.sparks);

        this.fireIcons = ['fire_white', 'fire_black', 'fire_white', 'fire_black', 'spark_white', 'spark_black']
            .map(n => ({gicon: fileIcon(this._themeDir, n), spark: n.startsWith('spark')})).filter(f => f.gicon);

        if (opts.floating) {
            const gicon = fileIcon(this._themeDir, 'alert');
            if (gicon) {
                const as = Math.round(size * ALERT.size);
                // the bubble and its unread-count badge pop in and out together
                this.alert = new St.Widget({width: as, height: as, reactive: true, visible: false,
                    layout_manager: new Clutter.FixedLayout(), style_class: 'kushum-alert'});
                this.alert.add_child(new St.Icon({gicon, icon_size: as}));
                const d = Math.max(16, Math.round(size * 0.15));
                this.alertCount = new St.Label({style_class: 'kushum-alert-count', visible: false,
                    y_align: Clutter.ActorAlign.CENTER,
                    style: `font-size: ${Math.round(d * 0.62)}px; min-width: ${d}px; height: ${d}px; ` +
                        `border-radius: ${Math.round(d / 2)}px;`});
                this.alertCount.clutter_text.x_align = Clutter.ActorAlign.CENTER;
                this.alertCount.set_position(Math.round(as * 0.70), Math.round(-as * 0.06));
                this.alert.add_child(this.alertCount);
                this.alert.set_position(Math.round(size * ALERT.x), Math.round(size * ALERT.y));
                this.alert.set_pivot_point(0.8, 0.9);
                this.add_child(this.alert);
            }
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
                gicon = Gio.FileIcon.new(Gio.File.new_for_path(path));
            else if (haveBase)
                gicon = Gio.FileIcon.new(Gio.File.new_for_path(`${dir}/base.png`));
            else
                gicon = Gio.ThemedIcon.new('face-smile-big-symbolic'); // photo missing: graceful fallback
            const icon = new St.Icon({gicon, icon_size: this._size, visible: name === 'base'});
            if (!haveBase)
                icon.add_style_class_name('kushum-avatar-fallback');
            this._faceLayer.add_child(icon);
            this._frames.set(name, icon);
        }
        this._current = 'base';
    }

    reload(dir) {
        this._loadFrames(dir);
    }

    get size() {
        return this._size;
    }

    setFrame(name) {
        if (name === this._current || !this._frames.has(name))
            return;
        this._frames.get(name).show();
        this._frames.get(this._current).hide();
        this._current = name;
    }

    get frame() {
        return this._current;
    }

    // the glass "!" bubble: pops in, shrinks away. count > 0 adds a badge
    // with the number of unread reminders.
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
            a.ease({opacity: 255, scale_x: 1, scale_y: 1, duration: 320, mode: Clutter.AnimationMode.EASE_OUT_BACK});
        } else {
            a.ease({opacity: 0, scale_x: 0.5, scale_y: 0.5, duration: 200, mode: Clutter.AnimationMode.EASE_IN_QUAD,
                onComplete: () => a.hide()});
        }
    }

    _setCount(count, bump) {
        const c = this.alertCount;
        if (!c)
            return;
        const text = count > 9 ? '9+' : String(count);
        if (count <= 0) {
            c.hide();
            c._count = 0;
            return;
        }
        const changed = c._count !== count;
        c._count = count;
        c.text = text;
        c.show();
        if (bump && changed && this.mapped) {
            c.set_pivot_point(0.5, 0.5);
            c.remove_all_transitions();
            c.set({scale_x: 1.45, scale_y: 1.45});
            c.ease({scale_x: 1, scale_y: 1, duration: 260, mode: Clutter.AnimationMode.EASE_OUT_BACK});
        }
    }

    get badgeCount() {
        return this.alertCount?.visible ? this.alertCount._count : 0;
    }

    get alertShown() {
        return !!this.alert?._wanted;
    }
});

const TRANSIENT = new Set(['attention', 'happy', 'celebrate', 'curious']);

export class Animator {
    constructor(avatar, level = 'full') {
        this._avatar = avatar;
        this._level = level;
        this._base = 'idle';
        this._timers = new Set();
        this._fxTimers = new Set();
        this._transient = false;
        this._tailRest = 0;
        this._mappedId = avatar.connect('notify::mapped', () => {
            if (avatar.mapped)
                this._restartLoop();
            else
                this._stopAll();
        });
    }

    destroy() {
        this._stopAll();
        for (const id of this._fxTimers)
            GLib.source_remove(id);
        this._fxTimers.clear();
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
    }

    get mood() {
        return this._base;
    }

    // persistent moods: idle | notification | sleep. Transient ones play once.
    setMood(mood) {
        if (!this._avatar)
            return;
        if (TRANSIENT.has(mood)) {
            this.play(mood);
            return;
        }
        if (mood === this._base && this._loopRunning)
            return;
        this._base = mood;
        if (!this._transient)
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
        switch (mood) {
        case 'attention':
            this._sequence([['ears_both', 140], ['base', 90], ['ear_left', 130], ['base', 80], ['ear_right', 130],
                ['base', 300]], done);
            this._bounce(2);
            this._swish(3, 18, 170);
            this.sprinkleFire(18);
            break;
        case 'happy':
            this._sequence([['happy', 1500], ['base', 0]], done);
            this._bounce(1);
            this._swish(2, 14, 220);
            this._particles(6, ['✦', '♥', '✧']);
            break;
        case 'celebrate':
            this._sequence([['happy', 2600], ['base', 0]], done);
            this._bounce(3);
            this._swish(4, 18, 160);
            this._particles(12, ['✦', '♥', '✧', '★', '♥']);
            this.sprinkleFire(10);
            this._wiggle(3);
            break;
        case 'curious':
            this._sequence([['look_left', 500], ['base', 160], ['look_right', 500], ['ear_left', 160], ['base', 200]], done);
            this._tilt(7, 900);
            this._swish(1, 10, 380);
            break;
        default:
            done();
        }
    }

    // -- loops ---------------------------------------------------------------
    _restartLoop() {
        this._stopAll();
        if (!this._avatar || !this._avatar.mapped)
            return;
        this._loopRunning = true;
        if (this._base === 'sleep') {
            this._avatar.setFrame('sleep');
            this._setTailRest(-14);
            if (this._level !== 'off')
                this._after(rand(600, 1500), () => this._sleepTick());
            return;
        }
        this._setTailRest(0);
        this._avatar.setFrame('base');
        if (this._level === 'off')
            return;
        if (this._base === 'notification' && this._level === 'full') {
            this._notifyCount = 0;
            this._after(400, () => this._notifyTick());
        }
        this._after(rand(1200, 3500), () => this._idleTick());
        if (this._avatar.tail)
            this._after(rand(900, 2500), () => this._tailTick());
        if (this._level === 'full')
            this._after(rand(300, 1200), () => this._floatTick());
    }

    _idleTick() {
        const r = Math.random();
        const full = this._level === 'full';
        if (r < 0.5)
            this._blink(Math.random() < 0.2);
        else if (r < 0.75 && full)
            this._breathe(1.035, 1300, 1500);
        else if (r < 0.88)
            this._glance();
        else if (full)
            this._sequence([[Math.random() < 0.5 ? 'ear_left' : 'ear_right', 150], ['base', 0]]);
        else
            this._blink(false);
        this._after(rand(3000, 7500), () => this._idleTick());
    }

    _tailTick() {
        const full = this._level === 'full';
        this._swish(full ? Math.ceil(rand(0.01, 2)) : 1, rand(9, full ? 16 : 9), rand(380, 560));
        this._after(full ? rand(2600, 6500) : rand(9000, 16000), () => this._tailTick());
    }

    // a slow hover so Kushum floats rather than sits
    _floatTick() {
        const a = this._avatar;
        const h = Math.max(2, Math.round(a.size * 0.04));
        a.ease({
            translation_y: -h, duration: 1700, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
            onComplete: () => a.ease({translation_y: 0, duration: 1700, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE}),
        });
        this._after(rand(4200, 7800), () => this._floatTick());
    }

    _notifyTick() {
        // a few gentle nudges, then calm down (don't animate forever)
        this._notifyCount++;
        this._sequence([['ears_both', 140], ['base', 0]]);
        this._bounce(1, 5);
        this._swish(2, 14, 200);
        this.sprinkleFire(7);
        if (this._notifyCount < 4)
            this._after(rand(5000, 8000), () => this._notifyTick());
    }

    _sleepTick() {
        if (this._level === 'full')
            this._breathe(1.025, 2400, 2600);
        this._zzz();
        this._after(rand(4200, 5600), () => this._sleepTick());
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

    // timers for effects that must survive _stopAll (fire sprinkles)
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
            a.remove_all_transitions();
            a.set({scale_x: 1, scale_y: 1, translation_y: 0, rotation_angle_z: 0});
            if (a.tail) {
                a.tail.remove_all_transitions();
                a.tail.rotation_angle_z = this._tailRest;
            }
            for (const c of a.fx.get_children()) {
                c.remove_all_transitions();
                c.destroy();
            }
        }
    }

    _sequence(steps, done) {
        const run = i => {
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

    _blink(double) {
        const s = [['blink_half', 55], ['blink', 85], ['blink_half', 55], ['base', 0]];
        this._sequence(double ? [...s.slice(0, 3), ['base', 140], ...s] : s);
    }

    _glance() {
        const side = Math.random() < 0.5 ? 'look_left' : 'look_right';
        this._sequence([[side, rand(700, 1300)], ['base', 0]]);
    }

    _breathe(scale, up, down) {
        const a = this._avatar;
        a.ease({
            scale_x: scale, scale_y: scale, duration: up, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE,
            onComplete: () => a.ease?.({scale_x: 1, scale_y: 1, duration: down, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE}),
        });
    }

    _setTailRest(deg) {
        this._tailRest = deg;
        const t = this._avatar?.tail;
        if (!t)
            return;
        if (this._level === 'off' || !this._avatar.mapped)
            t.rotation_angle_z = deg;
        else
            t.ease({rotation_angle_z: deg, duration: 900, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE});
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
                t.ease({rotation_angle_z: this._tailRest, duration: dur, mode: Clutter.AnimationMode.EASE_IN_OUT_SINE});
                return;
            }
            const damp = 0.45 + 0.55 * (n / total);
            t.ease({rotation_angle_z: this._tailRest + amp * dir * damp, duration: dur,
                mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, onComplete: () => step(n - 1, -dir)});
        };
        step(total, Math.random() < 0.5 ? 1 : -1);
    }

    _bounce(times, height = null) {
        if (this._level !== 'full')
            return;
        const a = this._avatar;
        const h = height ?? Math.max(8, Math.round(a.size * 0.1));
        const once = n => {
            if (n <= 0 || !this._avatar)
                return;
            a.ease({
                translation_y: -h, duration: 160, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                onComplete: () => a.ease({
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
        const a = this._avatar;
        a.ease({
            rotation_angle_z: deg, duration: 260, mode: Clutter.AnimationMode.EASE_OUT_BACK,
            onComplete: () => this._after(hold, () => a.ease({rotation_angle_z: 0, duration: 300,
                mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD})),
        });
    }

    _wiggle(times) {
        if (this._level !== 'full')
            return;
        const a = this._avatar;
        const step = (n, dir) => {
            if (n <= 0 || !this._avatar) {
                a.ease({rotation_angle_z: 0, duration: 120, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
                return;
            }
            a.ease({rotation_angle_z: 8 * dir, duration: 120, mode: Clutter.AnimationMode.EASE_IN_OUT_QUAD,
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
        const full = this._level === 'full';
        const count = full ? n : Math.ceil(n / 2);
        const size = av.size;
        const offset = Math.floor(Math.random() * 2);
        for (let i = 0; i < count; i++) {
            this._fxAfter(i * rand(35, 85), () => {
                const {gicon, spark} = av.fireIcons[(i + offset) % av.fireIcons.length];
                const ps = Math.round(size * (spark ? rand(0.14, 0.2) : rand(0.24, 0.34)));
                const p = new St.Icon({gicon, icon_size: ps});
                av.sparks.add_child(p);
                // spread over the top and both sides of the head
                const ang = -Math.PI / 2 + ((i / count) * 2 - 1) * Math.PI * 0.72 + rand(-0.2, 0.2);
                const r = rand(0.5, 0.64);
                const x0 = size / 2 + Math.cos(ang) * size * r - ps / 2;
                const y0 = size * 0.56 + Math.sin(ang) * size * r - ps * 0.8;
                p.set_position(Math.round(x0), Math.round(y0));
                p.set_pivot_point(0.5, 0.9);
                p.set({opacity: 0, scale_x: 0.2, scale_y: 0.2});
                p.ease({
                    opacity: 255, scale_x: 1, scale_y: 1, duration: 240, mode: Clutter.AnimationMode.EASE_OUT_BACK,
                    onComplete: () => p.ease({
                        translation_y: -size * (full ? rand(0.26, 0.48) : 0.18),
                        translation_x: Math.cos(ang) * size * rand(0.06, 0.18),
                        opacity: 0, scale_x: 0.5, scale_y: 0.5,
                        duration: rand(850, 1250), mode: Clutter.AnimationMode.EASE_IN_QUAD,
                        onComplete: () => p.destroy(),
                    }),
                });
                if (full) {
                    // flicker: sway like a little flame
                    p.ease({rotation_angle_z: rand(8, 14) * (Math.random() < 0.5 ? -1 : 1), duration: 170,
                        mode: Clutter.AnimationMode.EASE_IN_OUT_SINE, repeatCount: 5, autoReverse: true});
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
            p.ease({
                opacity: 255, duration: 120, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                onComplete: () => p.ease({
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
        z.ease({opacity: 230, duration: 400, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        z.ease({
            translation_y: -size * 0.4, translation_x: size * 0.12, duration: 2600,
            mode: Clutter.AnimationMode.EASE_OUT_SINE,
            onComplete: () => z.ease({opacity: 0, duration: 400, onComplete: () => z.destroy()}),
        });
    }
}
