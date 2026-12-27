// Glass background: a live, blurred copy of what is behind the widget,
// clipped to rounded corners.
//
// Shell.BlurEffect in BACKGROUND mode cannot be clipped to a rounded shape,
// so instead we show a Clutter.Clone of the window group (wallpaper +
// windows), offset so that it lines up with the screen, blur it in ACTOR
// mode inside a small clipped container, and mask the corners with a tiny
// GLSL effect. The clone only repaints when something underneath repaints,
// so an idle desktop costs nothing.

import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';
import St from 'gi://St';
import {typeName} from './typeid.js';

const MASK_DECL = 'uniform vec2 kushum_size; uniform float kushum_radius;';
const MASK_CODE = `
    vec2 p = cogl_tex_coord0_in.xy * kushum_size;
    vec2 h = kushum_size * 0.5;
    vec2 q = abs(p - h) - (h - vec2(kushum_radius));
    float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - kushum_radius;
    cogl_color_out *= clamp(0.5 - d, 0.0, 1.0);
`;

export const RoundedMaskEffect = GObject.registerClass({GTypeName: typeName('KushumRoundedMaskEffect')},
class KushumRoundedMaskEffect extends Shell.GLSLEffect {
    _init(params) {
        super._init(params);
        this._sizeLoc = this.get_uniform_location('kushum_size');
        this._radiusLoc = this.get_uniform_location('kushum_radius');
    }

    vfunc_build_pipeline() {
        this.add_glsl_snippet(Cogl.SnippetHook.FRAGMENT, MASK_DECL, MASK_CODE, false);
    }

    setGeometry(width, height, radius) {
        this.set_uniform_float(this._sizeLoc, 2, [Math.max(1, width), Math.max(1, height)]);
        this.set_uniform_float(this._radiusLoc, 1, [Math.min(radius, width / 2, height / 2)]);
        this.queue_repaint();
    }
});

export const GlassLayer = GObject.registerClass({GTypeName: typeName('KushumGlassLayer')},
class KushumGlassLayer extends St.Widget {
    _init(radius = 26) {
        super._init({
            x_expand: true, y_expand: true, reactive: false, clip_to_allocation: true,
            layout_manager: new Clutter.BinLayout(),
        });
        this._radius = radius;
        this._inner = new St.Widget({x_expand: true, y_expand: true, clip_to_allocation: true});
        this._clone = new Clutter.Clone({source: global.window_group, reactive: false});
        this._inner.add_child(this._clone);
        this.add_child(this._inner);

        this._blur = new Shell.BlurEffect({mode: Shell.BlurMode.ACTOR});
        // property names changed over GNOME versions (sigma -> radius)
        if ('radius' in this._blur)
            this._blur.radius = 36;
        else if ('sigma' in this._blur)
            this._blur.sigma = 18;
        this._blur.brightness = 0.9;
        this._inner.add_effect(this._blur);

        this._mask = new RoundedMaskEffect();
        this.add_effect(this._mask);
        this.connect('notify::allocation', () => this._syncGeometry());
    }

    set radius(r) {
        this._radius = r;
        this._syncGeometry();
    }

    _syncGeometry() {
        const box = this.get_allocation_box();
        this._mask.setGeometry(box.get_width(), box.get_height(), this._radius);
        this.syncPosition();
    }

    syncPosition() {
        if (!this.mapped || !this.has_allocation())
            return;
        // stage coordinates; the clone's origin must sit at the stage origin
        // (translation, not position: no relayout while we are being allocated)
        const [x, y] = this.get_transformed_position();
        this._clone.translation_x = -Math.round(x);
        this._clone.translation_y = -Math.round(y);
    }
});
