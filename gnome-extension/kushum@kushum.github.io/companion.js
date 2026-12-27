// The floating companion: Kushum's head and tail floating on the desktop
// (draggable, no background, no floating text), the expanded glass panel,
// quick-capture bar and context menu.
//
// Reminders and reactions never put text on the desktop. Kushum shows them
// with an animation (a sprinkle of black-and-white flames and a glass "!"),
// and clicking Kushum opens the panel, whose "now" card holds the message
// and its actions (Start, Make it a project, Snooze, Dismiss...).

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Graphene from 'gi://Graphene';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {GrabHelper} from 'resource:///org/gnome/shell/ui/grabHelper.js';

import {CatAvatar, Animator, overflowFor} from './avatar.js';
import {GlassLayer} from './glass.js';
import {typeName} from './typeid.js';
import {freshPath} from './spritecache.js';

const FACE = 80;            // floating head (logical px, before the scale setting)
const PANEL_AVATAR = 60;
const MARGIN = 12;
const DRAG_THRESHOLD = 6;

const STATUS_COLORS = {in_progress: '#7fd1ff', planned: '#c9c2ff', paused: '#f5c26b', idea: '#9be39b',
    completed: '#5bd68a', archived: '#888'};

// Run fn once the actor has been allocated (starting a transition on an
// unallocated actor makes Clutter log stage-view warnings).
function afterAllocation(actor, fn) {
    let done = false;
    let id = 0, timeout = 0;
    const run = () => {
        if (done)
            return;
        done = true;
        if (id)
            actor.disconnect(id);
        if (timeout)
            GLib.source_remove(timeout);
        fn();
    };
    id = actor.connect('notify::allocation', () => run());
    timeout = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 120, () => {
        timeout = 0;
        run();
        return GLib.SOURCE_REMOVE;
    });
}

function wrapLabel(text, styleClass) {
    const l = new St.Label({text: text ?? '', style_class: styleClass, x_expand: true});
    l.clutter_text.set_line_wrap(true);
    l.clutter_text.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR);
    l.clutter_text.set_ellipsize(Pango.EllipsizeMode.NONE);
    return l;
}

function iconButton(iconName, tooltip, onClick, styleClass = 'kushum-icon-btn') {
    const b = new St.Button({style_class: styleClass, can_focus: true, accessible_name: tooltip,
        child: new St.Icon({icon_name: iconName, style_class: 'kushum-btn-icon'})});
    b.connect('clicked', () => onClick());
    return b;
}

function textButton(label, onClick, styleClass = 'kushum-btn', iconName = null) {
    const box = new St.BoxLayout({style_class: 'kushum-btn-box'});
    if (iconName)
        box.add_child(new St.Icon({icon_name: iconName, style_class: 'kushum-btn-icon'}));
    box.add_child(new St.Label({text: label, y_align: Clutter.ActorAlign.CENTER}));
    const b = new St.Button({style_class: styleClass, can_focus: true, child: box});
    b.connect('clicked', () => onClick());
    return b;
}

function imageIcon(dir, names) {
    for (const n of names) {
        const path = `${dir}/${n}.png`;
        if (dir && GLib.file_test(path, GLib.FileTest.EXISTS))
            return Gio.FileIcon.new(Gio.File.new_for_path(freshPath(path)));
    }
    return Gio.ThemedIcon.new('face-smile-big-symbolic');
}

function elapsed(fromUnix) {
    const min = Math.max(0, Math.floor((Date.now() / 1000 - fromUnix) / 60));
    if (min < 60)
        return `${min} min`;
    return `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, '0')} min`;
}

// A glass card: [glass (blurred backdrop)] [tint] [content]
const GlassCard = GObject.registerClass({GTypeName: typeName('KushumGlassCard')},
class KushumGlassCard extends St.Widget {
    _init(styleClass, radius, content) {
        super._init({style_class: `kushum-card ${styleClass}`, layout_manager: new Clutter.BinLayout(),
            reactive: true});
        this._radius = radius;
        this.glass = null;
        this.tint = new St.Widget({style_class: 'kushum-tint', x_expand: true, y_expand: true});
        this.add_child(this.tint);
        this.body = content;
        this.add_child(content);
    }

    setBlur(enabled) {
        if (enabled && !this.glass) {
            try {
                const glass = new GlassLayer(this._radius);
                // destroyed from C with the card (extension disabled): drop the stale JS reference
                glass.connect('destroy', () => {
                    if (this.glass === glass)
                        this.glass = null;
                });
                this.glass = glass;
                this.insert_child_below(this.glass, this.tint);
            } catch (e) {
                console.warn(`[kushum] blur unavailable, using solid glass: ${e.message}`);
                this.glass = null;
            }
        } else if (!enabled && this.glass) {
            this.glass.destroy();
            this.glass = null;
        }
    }

    setRadius(r) {
        this._radius = r;
        if (this.glass)
            this.glass.radius = r;
    }

    syncGlass() {
        this.glass?.syncPosition();
    }
});

// The desktop cat: just Kushum (head + tail), no background. Draggable,
// clickable, focusable; it grows a little on hover.
const FloatingCat = GObject.registerClass({GTypeName: typeName('KushumFloatingCat')},
class KushumFloatingCat extends St.Widget {
    _init() {
        super._init({style_class: 'kushum-float', layout_manager: new Clutter.FixedLayout(), reactive: true,
            track_hover: true, can_focus: true, pivot_point: new Graphene.Point({x: 0.5, y: 0.5})});
        this.connect('notify::hover', () => {
            const s = this.hover ? 1.06 : 1;
            this.ease({scale_x: s, scale_y: s, duration: 180, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        });
    }

    syncGlass() {
    }
});

export class Companion {
    constructor(extension, settings, backend) {
        this._ext = extension;
        this._settings = settings;
        this._backend = backend;
        this._state = null;
        this._appearance = {theme: 'auto', accent: '#b58cff', opacity: 0.72, blur: true, scale: 1.0,
            show_text: true, animations: 'full', show_over_fullscreen: false};
        this._timers = new Set();
        this._chrome = [];
        this._innerCards = [];
        this._logos = [];
        this._attentionEvent = null;   // reminder/question waiting for a click on Kushum
        this._nowEvent = null;         // ... shown in the panel's "now" card
        this._unread = 0;
        this._titleText = '';
        this._subtitleText = '';
        this._expanded = false;
        this._interfaceSettings = null;
        this._themeDir = `${extension.path}/sprites`;
        this._spritesDir = this._themeDir;

        this._buildCat();
        this._buildPanel();
        this._buildCapture();
        this._buildMenu();
        this._trackChrome();

        this._grabHelper = new GrabHelper(this._panelRoot);
        this._captureGrab = new GrabHelper(this._captureRoot);

        try {
            this._interfaceSettings = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
            this._colorId = this._interfaceSettings.connect('changed::color-scheme', () => this._applyStyle());
        } catch {
            this._interfaceSettings = null;
        }

        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => this._restorePosition());
        this._workareasId = global.display.connect('workareas-changed', () => this._restorePosition());
        this._settingsIds = [
            settings.connect('changed::hidden', () => this._syncVisibility()),
            settings.connect('changed::hidden-until', () => this._syncVisibility()),
        ];
        this._applyStyle();
        this._restorePosition();
        this._renderOffline();
        this._syncVisibility();
    }

    // ------------------------------------------------------------------
    // construction
    // ------------------------------------------------------------------
    _addChrome(child) {
        // wrapper so the layout manager's fullscreen tracking (which toggles
        // the wrapper) never fights with our own show/hide of the child
        const wrapper = new St.Widget({layout_manager: new Clutter.FixedLayout(), reactive: false});
        wrapper.add_child(child);
        this._chrome.push(wrapper);
        return wrapper;
    }

    _trackChrome() {
        const track = !this._appearance.show_over_fullscreen;
        for (const w of this._chrome) {
            if (w.get_parent())
                Main.layoutManager.removeChrome(w);
            Main.layoutManager.addChrome(w, {trackFullscreen: track});
        }
        this._trackedFullscreen = track;
    }

    _newAvatar(size) {
        const avatar = new CatAvatar(size, this._spritesDir, {floating: true, themeDir: this._themeDir});
        // clicking the "!" or the tail acts like clicking Kushum (events bubble to the cat)
        return avatar;
    }

    _buildCat() {
        this._avatar = this._newAvatar(FACE);
        this._animator = new Animator(this._avatar, 'full');

        this._pill = new FloatingCat();
        this._pill.add_child(this._avatar);
        this._pill.accessible_name = 'Kushum';
        this._pill.connect('button-press-event', (a, e) => this._onPress(e));
        this._pill.connect('motion-event', (a, e) => this._onMotion(e));
        this._pill.connect('button-release-event', (a, e) => this._onRelease(e));
        this._pill.connect('touch-event', (a, e) => this._onTouch(e));
        this._pill.connect('key-press-event', (a, e) => {
            const sym = e.get_key_symbol();
            if (sym === Clutter.KEY_Return || sym === Clutter.KEY_space) {
                this.togglePanel();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });
        this._pill.connect('notify::allocation', () => this._queueClamp());
        this._root = this._addChrome(this._pill);
    }

    _innerCard(child, styleClass, radius = 24) {
        const card = new St.Bin({style_class: `kushum-inner ${styleClass}`, child, x_expand: true,
            x_align: Clutter.ActorAlign.FILL});
        card._radius = radius;
        this._innerCards.push(card);
        return card;
    }

    // "Ask anything"-style bar: [Kushum] [entry] [send]
    _askBar(entry, onSubmit) {
        const logoIcon = new St.Icon({gicon: imageIcon(this._spritesDir, ['icon', 'base']), icon_size: 26});
        this._logos.push(logoIcon);
        const logo = new St.Bin({style_class: 'kushum-ask-logo', child: logoIcon, y_align: Clutter.ActorAlign.CENTER});
        const send = iconButton('go-up-symbolic', 'Save idea', onSubmit, 'kushum-ask-send');
        send.y_align = Clutter.ActorAlign.CENTER;
        entry.y_align = Clutter.ActorAlign.CENTER;
        const bar = new St.BoxLayout({style_class: 'kushum-ask', x_expand: true});
        bar.add_child(logo);
        bar.add_child(entry);
        bar.add_child(send);
        return bar;
    }

    _buildPanel() {
        const box = new St.BoxLayout({style_class: 'kushum-panel-box', vertical: true});

        // -- hero card: Kushum, date, greeting, message, stats, personality
        this._panelAvatar = new CatAvatar(PANEL_AVATAR, this._spritesDir, {themeDir: this._themeDir});
        this._panelAnimator = new Animator(this._panelAvatar, 'full');
        const disc = new St.Bin({style_class: 'kushum-hero-disc', child: this._panelAvatar,
            y_align: Clutter.ActorAlign.START});
        this._panelDate = new St.Label({style_class: 'kushum-hero-date'});
        this._panelGreeting = new St.Label({style_class: 'kushum-panel-greeting'});
        this._panelGreeting.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        this._panelMessage = wrapLabel('', 'kushum-panel-message');
        const fire = new St.Icon({gicon: imageIcon(this._themeDir, ['fire_white']), icon_size: 14,
            style_class: 'kushum-chip-fire'});
        this._statsLabel = new St.Label({style_class: 'kushum-stats', y_align: Clutter.ActorAlign.CENTER});
        this._statsLabel.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        this._statsChip = new St.BoxLayout({style_class: 'kushum-stat-chip', visible: false,
            x_align: Clutter.ActorAlign.START});
        this._statsChip.add_child(fire);
        this._statsChip.add_child(this._statsLabel);
        this._personalityRow = new St.BoxLayout({style_class: 'kushum-personality-row'});
        this._personalityButtons = {};
        for (const [key, label] of [['gentle', 'Gentle'], ['strict', 'Strict'], ['chaotic', 'Chaotic']]) {
            const b = textButton(label, () => this._backend.action('set_personality', {name: key}), 'kushum-chip');
            b.toggle_mode = false;
            this._personalityButtons[key] = b;
            this._personalityRow.add_child(b);
        }
        const headText = new St.BoxLayout({vertical: true, x_expand: true, style_class: 'kushum-panel-headtext'});
        headText.add_child(this._panelDate);
        headText.add_child(this._panelGreeting);
        headText.add_child(this._panelMessage);
        headText.add_child(this._statsChip);
        headText.add_child(this._personalityRow);
        const header = new St.BoxLayout({style_class: 'kushum-panel-header'});
        header.add_child(disc);
        header.add_child(headText);
        const close = iconButton('window-close-symbolic', 'Close', () => this.collapse());
        close.y_align = Clutter.ActorAlign.START;
        header.add_child(close);
        box.add_child(this._innerCard(header, 'kushum-hero', 26));

        // -- "now" card: the reminder / question Kushum is holding, or what's next
        this._nowTitle = new St.Label({style_class: 'kushum-now-title'});
        this._nowText = wrapLabel('', 'kushum-now-text');
        this._nowSub = wrapLabel('', 'kushum-now-sub');
        const nowText = new St.BoxLayout({vertical: true, x_expand: true, style_class: 'kushum-now-textbox',
            y_align: Clutter.ActorAlign.CENTER});
        nowText.add_child(this._nowTitle);
        nowText.add_child(this._nowText);
        nowText.add_child(this._nowSub);
        this._nowPrimary = new St.BoxLayout({style_class: 'kushum-now-primary', y_align: Clutter.ActorAlign.CENTER});
        const nowTop = new St.BoxLayout({style_class: 'kushum-now-top'});
        nowTop.add_child(nowText);
        nowTop.add_child(this._nowPrimary);
        this._nowActions = new St.BoxLayout({style_class: 'kushum-bubble-actions', visible: false});
        this._snoozeRow = new St.BoxLayout({style_class: 'kushum-bubble-actions', visible: false});
        for (const [label, min] of [['15 min', 15], ['1 hour', 60], ['3 hours', 180], ['Tomorrow', 'tomorrow']])
            this._snoozeRow.add_child(textButton(label, () => this._snooze(min), 'kushum-chip'));
        const nowBox = new St.BoxLayout({vertical: true, style_class: 'kushum-now-box'});
        nowBox.add_child(nowTop);
        nowBox.add_child(this._nowActions);
        nowBox.add_child(this._snoozeRow);
        this._nowCard = this._innerCard(nowBox, 'kushum-now', 26);
        box.add_child(this._nowCard);

        // -- lists
        this._sections = new St.BoxLayout({style_class: 'kushum-sections', vertical: true});
        this._scroll = new St.ScrollView({style_class: 'kushum-scroll', hscrollbar_policy: St.PolicyType.NEVER,
            vscrollbar_policy: St.PolicyType.AUTOMATIC, overlay_scrollbars: true, child: this._sections,
            x_expand: true, y_expand: true});
        box.add_child(this._innerCard(this._scroll, 'kushum-list', 24));

        // -- quick actions
        const grid = new Clutter.GridLayout({column_homogeneous: true, column_spacing: 6, row_spacing: 6});
        const actions = new St.Widget({style_class: 'kushum-actions', layout_manager: grid});
        const qa = [
            ['list-add-symbolic', 'Add Project', () => this._dashboard('new-project')],
            ['edit-paste-symbolic', 'Capture Idea', () => this._entry.grab_key_focus()],
            ['media-playback-start-symbolic', 'Start Project', () => this._startTop()],
            ['view-list-bullet-symbolic', 'View Tasks', () => this._dashboard('tasks')],
            ['alarm-symbolic', 'Reminder', () => this._dashboard('new-reminder')],
            ['folder-open-symbolic', 'Open Folder', () => this._openTopDir()],
            ['document-open-recent-symbolic', 'History', () => this._dashboard('history')],
            ['preferences-system-symbolic', 'Settings', () => this._dashboard('settings')],
        ];
        qa.forEach(([icon, label, fn], i) => {
            const b = new St.Button({style_class: 'kushum-action', can_focus: true});
            const v = new St.BoxLayout({vertical: true, style_class: 'kushum-action-box'});
            v.add_child(new St.Icon({icon_name: icon, style_class: 'kushum-action-icon'}));
            v.add_child(new St.Label({text: label, style_class: 'kushum-action-label', x_align: Clutter.ActorAlign.CENTER}));
            b.set_child(v);
            b.connect('clicked', fn);
            grid.attach(b, i % 4, Math.floor(i / 4), 1, 1);
        });
        box.add_child(actions);

        // -- quick capture bar
        this._entry = new St.Entry({style_class: 'kushum-entry', hint_text: 'Capture an idea…',
            can_focus: true, x_expand: true});
        const submit = () => {
            const text = this._entry.get_text().trim();
            if (!text)
                return;
            this._entry.set_text('');
            this._backend.action('capture_idea', {text, source: 'companion'}).then(() => this._refreshPanel());
        };
        this._entry.clutter_text.connect('activate', submit);
        box.add_child(this._askBar(this._entry, submit));

        this._panelCard = new GlassCard('kushum-panel', 34, box);
        this._panel = new St.Widget({layout_manager: new Clutter.BinLayout(), visible: false, reactive: true});
        this._panel.add_child(this._panelCard);
        this._panel.set_pivot_point(0.5, 1.0);
        this._panelRoot = this._addChrome(this._panel);
    }

    _buildCapture() {
        this._captureEntry = new St.Entry({style_class: 'kushum-entry', hint_text: 'New idea… Enter to save · Esc to cancel',
            can_focus: true, x_expand: true});
        const submit = () => {
            const text = this._captureEntry.get_text().trim();
            this._closeCapture();
            if (text)
                this._backend.action('capture_idea', {text, source: 'quick-capture'});
        };
        this._captureEntry.clutter_text.connect('activate', submit);
        const box = new St.BoxLayout({style_class: 'kushum-capture-box'});
        box.add_child(this._askBar(this._captureEntry, submit));
        this._captureCard = new GlassCard('kushum-capture', 30, box);
        this._capture = new St.Widget({layout_manager: new Clutter.BinLayout(), visible: false, reactive: true});
        this._capture.add_child(this._captureCard);
        this._captureRoot = this._addChrome(this._capture);
    }

    _buildMenu() {
        this._menu = new PopupMenu.PopupMenu(this._pill, 0.1, St.Side.TOP);
        this._menu.actor.add_style_class_name('kushum-menu');
        Main.uiGroup.add_child(this._menu.actor);
        this._menu.actor.hide();
        this._menuManager = new PopupMenu.PopupMenuManager(this._pill);
        this._menuManager.addMenu(this._menu);
        this.fillMenu(this._menu);
    }

    toggleMenu() {
        if (!this._menu.isOpen)
            this.fillMenu(this._menu); // (an empty PopupMenu refuses to open, so fill first)
        this._menu.toggle();
    }

    // Shared by the cat's right-click menu and the top-bar indicator.
    fillMenu(menu, {fromIndicator = false} = {}) {
        menu.removeAll();
        const s = this._state;
        const running = this._backend.connected;
        if (fromIndicator) {
            const hidden = this.isHiddenByUser();
            menu.addAction(hidden ? 'Show companion' : 'Hide companion', () => this.setHidden(!hidden));
        }
        if (running) {
            menu.addAction('Open companion', () => {
                this.setHidden(false);
                this.expand();
            });
            menu.addAction('Capture an idea…', () => this.quickCapture());
            if (s?.session)
                menu.addAction(`Stop working on ${s.session.project_name}`, () => this._backend.action('stop_session'));
            else if (s?.project)
                menu.addAction(`Start: ${s.project.name}`, () => this._backend.action('start_project', {id: s.project.id}));
            if (s?.paused_until && s.paused_until > Date.now() / 1000)
                menu.addAction('Resume reminders', () => this._backend.action('resume_all'));
            else
                menu.addAction('Snooze all reminders for 1 hour', () => this._backend.action('snooze_all', {minutes: 60}));

            const sub = new PopupMenu.PopupSubMenuMenuItem(`Personality: ${s?.personality ?? 'gentle'}`);
            for (const [key, label] of [['gentle', 'Gentle cat'], ['strict', 'Strict cat'], ['chaotic', 'Chaotic cat']]) {
                const item = sub.menu.addAction(label, () => this._backend.action('set_personality', {name: key}));
                item.setOrnament(s?.personality === key ? PopupMenu.Ornament.CHECK : PopupMenu.Ornament.NONE);
            }
            menu.addMenuItem(sub);
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            menu.addAction('Dashboard', () => this._dashboard('today'));
            menu.addAction('Browser capture setup', () => this._backend.action('open_capture_page'));
            menu.addAction('Settings', () => this._dashboard('settings'));
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        }
        if (!fromIndicator) {
            menu.addAction('Hide for 1 hour', () => this.hideFor(3600));
            menu.addAction('Hide until tomorrow', () => this.hideFor(this._secondsUntilTomorrow()));
            menu.addAction('Hide companion (Super+Alt+K to show)', () => this.setHidden(true));
        }
        if (running)
            menu.addAction('Quit KushumPulse (until next login)', () => this._backend.action('quit'));
        else
            menu.addAction('Start KushumPulse', () => this._backend.start(true));
    }

    // ------------------------------------------------------------------
    // appearance
    // ------------------------------------------------------------------
    _isDark() {
        const t = this._appearance.theme;
        if (t === 'dark')
            return true;
        if (t === 'light')
            return false;
        try {
            return this._interfaceSettings.get_string('color-scheme') === 'prefer-dark';
        } catch {
            return true;
        }
    }

    _applyStyle() {
        const a = this._appearance;
        const dark = this._isDark();
        const blur = a.blur;
        let alpha = blur ? a.opacity : Math.max(a.opacity, 0.9);
        alpha = Math.max(0.2, Math.min(1, alpha));
        // smoky frosted glass (dark) or milky glass (light)
        const top = dark ? `rgba(78,74,82,${(alpha * 0.6).toFixed(2)})` : `rgba(255,255,255,${(alpha * 0.74).toFixed(2)})`;
        const bottom = dark ? `rgba(22,20,26,${Math.min(1, alpha * 0.86 + 0.04).toFixed(2)})`
            : `rgba(230,228,236,${Math.min(1, alpha * 0.86 + 0.04).toFixed(2)})`;
        const border = dark ? 'rgba(255,255,255,0.24)' : 'rgba(255,255,255,0.9)';
        const innerTop = dark ? 'rgba(255,255,255,0.15)' : 'rgba(255,255,255,0.66)';
        const innerBottom = dark ? 'rgba(255,255,255,0.045)' : 'rgba(255,255,255,0.32)';
        const innerBorder = dark ? 'rgba(255,255,255,0.20)' : 'rgba(255,255,255,0.95)';
        const fg = dark ? '#f7f6f9' : '#1d1b22';
        const muted = dark ? 'rgba(247,246,249,0.66)' : 'rgba(29,27,34,0.6)';
        const accent = a.accent;
        const scale = a.scale;
        this._palette = {fg, muted, accent, dark};

        // St renders box-shadow of large translucent gradient boxes as a hard
        // rectangle, so the big cards get none.
        const style = (card, radius) => {
            card.setRadius(radius);
            card.setBlur(blur);
            card.tint.style = `border-radius: ${radius}px; background-gradient-direction: vertical;` +
                ` background-gradient-start: ${top}; background-gradient-end: ${bottom};` +
                ` border: 1px solid ${border};`;
            card.body.style = `color: ${fg};`;
            if (dark)
                card.body.remove_style_class_name('kushum-light');
            else
                card.body.add_style_class_name('kushum-light');
        };
        style(this._panelCard, 34);
        style(this._captureCard, 30);
        for (const c of this._innerCards) {
            c.style = `border-radius: ${c._radius}px; background-gradient-direction: vertical;` +
                ` background-gradient-start: ${innerTop}; background-gradient-end: ${innerBottom};` +
                ` border: 1px solid ${innerBorder};`;
        }

        // size of the floating cat
        const av = Math.round(FACE * scale);
        if (this._avatar.size !== av) {
            this._animator.destroy();
            this._avatar.destroy();
            this._avatar = this._newAvatar(av);
            this._animator = new Animator(this._avatar, a.animations);
            this._pill.add_child(this._avatar);
            this._syncAlert(false);
            this._queueClamp();
        }
        this._panelGreeting.style = `color: ${fg};`;
        this._panelDate.style = `color: ${fg};`;
        this._panelMessage.style = `color: ${muted};`;
        this._nowSub.style = `color: ${muted};`;
        this._animator.setLevel(a.animations);
        this._panelAnimator.setLevel(a.animations);
        const wantTrack = !a.show_over_fullscreen;
        if (this._trackedFullscreen !== undefined && this._trackedFullscreen !== wantTrack)
            this._trackChrome();
        this._renderPersonality();
    }

    setAppearance(app) {
        if (!app)
            return;
        const before = JSON.stringify(this._appearance);
        this._appearance = Object.assign({}, this._appearance, app);
        if (JSON.stringify(this._appearance) !== before)
            this._applyStyle();
    }

    setSpritesDir(dir) {
        if (!dir || dir === this._spritesDir)
            return;
        this._spritesDir = dir;
        this._avatar.reload(dir);
        this._panelAvatar.reload(dir);
        for (const l of this._logos)
            l.gicon = imageIcon(dir, ['icon', 'base']);
    }

    // ------------------------------------------------------------------
    // position & dragging
    // ------------------------------------------------------------------
    _monitorForPoint(x, y) {
        const mons = Main.layoutManager.monitors;
        for (const m of mons) {
            if (x >= m.x && x < m.x + m.width && y >= m.y && y < m.y + m.height)
                return m;
        }
        return Main.layoutManager.primaryMonitor ?? mons[0];
    }

    // the tail and the "!" reach outside the head's box; keep them on screen too
    _overflow() {
        return overflowFor(this._avatar.size);
    }

    _clamp(x, y) {
        const [w, h] = this._pill.get_size();
        const o = this._overflow();
        const m = this._monitorForPoint(x + w / 2, y + h / 2);
        if (!m)
            return [x, y];
        const wa = Main.layoutManager.getWorkAreaForMonitor(m.index);
        const nx = Math.round(Math.max(wa.x + MARGIN / 2 + o.left, Math.min(x, wa.x + wa.width - w - MARGIN / 2 - o.right)));
        const ny = Math.round(Math.max(wa.y + MARGIN / 2 + o.top, Math.min(y, wa.y + wa.height - h - MARGIN / 2 - o.bottom)));
        return [nx, ny];
    }

    _restorePosition() {
        let x = this._settings.get_int('position-x');
        let y = this._settings.get_int('position-y');
        const [w, h] = this._pill.get_preferred_size().slice(2);
        if (x < 0 || y < 0) {
            const m = Main.layoutManager.primaryMonitor;
            if (!m)
                return;
            const wa = Main.layoutManager.getWorkAreaForMonitor(m.index);
            const o = this._overflow();
            x = wa.x + wa.width - (w || FACE) - 40 - o.right;
            y = wa.y + wa.height - (h || FACE) - 40;
        }
        const [cx, cy] = this._clamp(x, y);
        this._root.set_position(cx, cy);
    }

    _queueClamp() {
        if (this._clampId || this._press)
            return;
        this._clampId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._clampId = 0;
            const [cx, cy] = this._clamp(this._root.x, this._root.y);
            if (cx !== this._root.x || cy !== this._root.y)
                this._root.set_position(cx, cy);
            return GLib.SOURCE_REMOVE;
        });
    }

    _savePosition() {
        this._settings.set_int('position-x', Math.round(this._root.x));
        this._settings.set_int('position-y', Math.round(this._root.y));
    }

    moveTo(x, y, save = true) {
        const [cx, cy] = this._clamp(x, y);
        this._root.set_position(cx, cy);
        if (save)
            this._savePosition();
    }

    get position() {
        return [this._root.x, this._root.y];
    }

    _startPress(x, y) {
        this._press = {x, y, rx: this._root.x, ry: this._root.y, dragging: false};
        this._dragGrab = global.stage.grab(this._pill);
    }

    _movePress(x, y) {
        const p = this._press;
        if (!p)
            return false;
        const dx = x - p.x, dy = y - p.y;
        if (!p.dragging && Math.hypot(dx, dy) > DRAG_THRESHOLD) {
            p.dragging = true;
            this._pill.add_style_pseudo_class('dragging');
            this.collapse(false);
            this._menu.close();
        }
        if (p.dragging) {
            const stage = global.stage;
            const [w, h] = this._pill.get_size();
            const o = this._overflow();
            const nx = Math.max(o.left, Math.min(p.rx + dx, stage.width - w - o.right));
            const ny = Math.max(o.top, Math.min(p.ry + dy, stage.height - h - o.bottom));
            this._root.set_position(Math.round(nx), Math.round(ny));
        }
        return true;
    }

    _endPress(click) {
        const p = this._press;
        this._press = null;
        this._dragGrab?.dismiss();
        this._dragGrab = null;
        if (!p)
            return;
        if (p.dragging) {
            this._pill.remove_style_pseudo_class('dragging');
            const [cx, cy] = this._clamp(this._root.x, this._root.y);
            this._root.ease({x: cx, y: cy, duration: 180, mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                onComplete: () => this._savePosition()});
        } else if (click) {
            this._onClick();
        }
    }

    _onPress(event) {
        const button = event.get_button();
        if (button === 1) {
            const [x, y] = event.get_coords();
            this._startPress(x, y);
            return Clutter.EVENT_STOP;
        }
        if (button === 3) {
            this.collapse(false);
            this.toggleMenu();
            return Clutter.EVENT_STOP;
        }
        return Clutter.EVENT_PROPAGATE;
    }

    _onMotion(event) {
        if (!this._press)
            return Clutter.EVENT_PROPAGATE;
        const [x, y] = event.get_coords();
        this._movePress(x, y);
        return Clutter.EVENT_STOP;
    }

    _onRelease(event) {
        if (!this._press || event.get_button() !== 1)
            return Clutter.EVENT_PROPAGATE;
        this._endPress(true);
        return Clutter.EVENT_STOP;
    }

    _onTouch(event) {
        const type = event.type();
        const [x, y] = event.get_coords();
        if (type === Clutter.EventType.TOUCH_BEGIN) {
            this._startPress(x, y);
            return Clutter.EVENT_STOP;
        }
        if (type === Clutter.EventType.TOUCH_UPDATE) {
            this._movePress(x, y);
            return Clutter.EVENT_STOP;
        }
        if (type === Clutter.EventType.TOUCH_END || type === Clutter.EventType.TOUCH_CANCEL) {
            this._endPress(type === Clutter.EventType.TOUCH_END);
            return Clutter.EVENT_STOP;
        }
        return Clutter.EVENT_PROPAGATE;
    }

    _onClick() {
        if (!this._backend.connected) {
            this._setTitle('Waking Kushum up…', '');
            this._animator.play('curious');
            this._backend.start(true);
            return;
        }
        // a sleeping Kushum wakes up for a moment when clicked
        if (this._animator.mood === 'sleep')
            this._animator.poke();
        // with a reminder/question waiting, the click opens it in the panel
        this.togglePanel();
    }

    // ------------------------------------------------------------------
    // visibility
    // ------------------------------------------------------------------
    isHiddenByUser() {
        if (this._settings.get_boolean('hidden'))
            return true;
        const until = Number(this._settings.get_int64('hidden-until'));
        return until > Date.now() / 1000;
    }

    setHidden(hidden) {
        this._settings.set_int64('hidden-until', 0);
        this._settings.set_boolean('hidden', hidden);
    }

    toggleHidden() {
        this.setHidden(!this.isHiddenByUser());
    }

    hideFor(seconds) {
        this._settings.set_boolean('hidden', false);
        this._settings.set_int64('hidden-until', Math.floor(Date.now() / 1000 + seconds));
    }

    _secondsUntilTomorrow() {
        const now = GLib.DateTime.new_now_local();
        const tomorrow = GLib.DateTime.new_local(now.get_year(), now.get_month(), now.get_day_of_month(), 8, 0, 0)
            .add_days(1);
        return Math.max(600, tomorrow.to_unix() - now.to_unix());
    }

    _syncVisibility() {
        if (this._unhideTimer) {
            GLib.source_remove(this._unhideTimer);
            this._unhideTimer = 0;
        }
        const until = Number(this._settings.get_int64('hidden-until'));
        const now = Date.now() / 1000;
        if (until > now) {
            this._unhideTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, Math.ceil(until - now) + 1, () => {
                this._unhideTimer = 0;
                this._settings.set_int64('hidden-until', 0);
                return GLib.SOURCE_REMOVE;
            });
        }
        const visible = !this.isHiddenByUser() && !this._backend.quit;
        if (!visible) {
            this.collapse(false);
            this._clearAttention();
            this._closeCapture();
        }
        this._pill.visible = visible;
        if (visible)
            this._queueClamp();
    }

    // ------------------------------------------------------------------
    // state rendering
    // ------------------------------------------------------------------
    // Nothing is written next to the cat; the text only feeds the screen
    // reader name and the panel.
    _setTitle(title, subtitle) {
        this._titleText = title ?? '';
        this._subtitleText = subtitle ?? '';
        this._pill.accessible_name = this._titleText ? `Kushum: ${this._titleText}` : 'Kushum';
    }

    _renderOffline() {
        this._setTitle(this._backend.quit ? 'Kushum is off' : 'Kushum is waking up…',
            this._backend.quit ? 'Click to start' : 'Starting the backend');
        this._unread = 0;
        this._syncAlert();
        this._animator.setMood('sleep');
    }

    setConnected(connected) {
        if (!connected) {
            this._state = null;
            this._renderOffline();
            this.collapse(false);
            this._clearAttention();
        }
        this._syncVisibility();
    }

    update(state) {
        this._state = state;
        this.setAppearance(state.appearance);
        this.setSpritesDir(state.sprites_dir);
        this._setTitle(state.title || '', state.subtitle || '');
        this._unread = state.unread || 0;
        // answered somewhere else (GNOME banner, dashboard): drop the waiting "!"
        if (this._unread === 0 && this._attentionEvent?.type === 'reminder')
            this._clearAttention();
        this._syncAlert();
        if (!this._animatorBusyWithReminder())
            this._animator.setMood(this._moodFor(state));
        this._panelAnimator.setMood(state.mood === 'sleep' ? 'sleep' : 'idle');
        this._pill.opacity = state.mood === 'sleep' ? 225 : 255;
        this._renderPersonality();
        if (this._expanded)
            this._queuePanelRefresh();
    }

    // notification and sleep come from the backend; a running work session makes Kushum calm and focused
    _moodFor(state) {
        if (state.mood === 'notification' || state.mood === 'sleep')
            return state.mood;
        return state.session ? 'working' : 'idle';
    }

    _animatorBusyWithReminder() {
        return this._attentionEvent?.type === 'reminder';
    }

    _syncAlert(animate = true) {
        this._avatar.setAlert(!!this._attentionEvent || this._unread > 0, animate, this._unread);
    }

    _renderPersonality() {
        const cur = this._state?.personality;
        for (const [k, b] of Object.entries(this._personalityButtons ?? {})) {
            if (k === cur)
                b.add_style_pseudo_class('checked');
            else
                b.remove_style_pseudo_class('checked');
        }
    }

    // ------------------------------------------------------------------
    // events from the backend
    // ------------------------------------------------------------------
    onEvent(ev) {
        if (!ev || !this._pill.visible)
            return;
        if (ev.type === 'reminder')
            this._showReminder(ev);
        else if (ev.type === 'reaction')
            this._showReaction(ev);
    }

    _showReminder(ev) {
        // the attention animation sprinkles black-and-white flames around Kushum
        this._animator.play('attention');
        this._after(1200, () => this._animator.setMood('notification'));
        if (this._expanded) {
            this._panelAnimator.play('attention');
            this._nowEvent = ev;
            this._snoozeRow.visible = false;
            this._queuePanelRefresh();
            return;
        }
        this._setAttention(ev, (ev.timeout || 90) * 1000);
    }

    _showReaction(ev) {
        const mood = ev.mood || 'happy';
        if (mood === 'sleep')
            this._animator.setMood('sleep');
        else
            this._animator.play(mood);
        const asks = (ev.buttons || []).length > 0;
        if (this._expanded) {
            this._panelAnimator.play(mood);
            this._panelMessage.text = ev.message || '';
            if (asks) {
                this._nowEvent = ev;
                this._snoozeRow.visible = false;
            }
            this._queuePanelRefresh();
            return;
        }
        if (this._animatorBusyWithReminder())
            return;
        // a question (with buttons) waits behind the "!" until Kushum is clicked;
        // anything else is just Kushum's animation, no text on the desktop
        if (asks)
            this._setAttention(ev, (ev.timeout || 20) * 1000);
    }

    async _act(ev, what) {
        this._nowEvent = null;
        this._snoozeRow.visible = false;
        if (what === 'start') {
            this.collapse();
            await this._backend.action('start_project', {id: ev.project.id, notification_id: ev.id});
        } else if (what === 'make_project') {
            await this._backend.action('chat_to_project', {conversation_id: ev.conversation.id, notification_id: ev.id});
        } else if (what === 'dismiss') {
            await this._backend.action('dismiss', {notification_id: ev.id, quiet: true});
        }
        this._queuePanelRefresh();
    }

    _snooze(min) {
        const ev = this._nowEvent;
        this._nowEvent = null;
        this._snoozeRow.visible = false;
        if (!ev)
            return;
        const minutes = min === 'tomorrow' ? Math.round(this._secondsUntilTomorrow() / 60) : min;
        this._backend.action('snooze', {notification_id: ev.id, minutes}).then(() => this._queuePanelRefresh());
    }

    _setAttention(ev, timeoutMs) {
        this._clearAttentionTimers();
        this._attentionEvent = ev;
        this._syncAlert();
        this._startAttentionTimeout(ev, timeoutMs);
    }

    _startAttentionTimeout(ev, ms) {
        this._attentionTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this._attentionTimer = 0;
            if (ev.type !== 'reminder') {
                this._clearAttention();
                return GLib.SOURCE_REMOVE;
            }
            // only count it as "ignored" if the user is actually at the computer
            const monitor = global.backend.get_core_idle_monitor();
            if (monitor.get_idletime() > 60000) {
                this._activeWatch = monitor.add_user_active_watch(() => {
                    this._activeWatch = 0;
                    this._startAttentionTimeout(ev, 30000);
                });
                return GLib.SOURCE_REMOVE;
            }
            this._clearAttention();
            this._backend.action('ignored', {notification_id: ev.id});
            return GLib.SOURCE_REMOVE;
        });
    }

    _clearAttentionTimers() {
        if (this._attentionTimer) {
            GLib.source_remove(this._attentionTimer);
            this._attentionTimer = 0;
        }
        if (this._activeWatch) {
            global.backend.get_core_idle_monitor().remove_watch(this._activeWatch);
            this._activeWatch = 0;
        }
    }

    _clearAttention() {
        this._clearAttentionTimers();
        const wasReminder = this._attentionEvent?.type === 'reminder';
        this._attentionEvent = null;
        this._syncAlert();
        if (wasReminder && this._state)
            this._animator.setMood(this._moodFor(this._state));
    }

    // ------------------------------------------------------------------
    // expanded panel
    // ------------------------------------------------------------------
    togglePanel() {
        if (this._expanded)
            this.collapse();
        else
            this.expand();
    }

    expand() {
        if (this._expanded || !this._pill.visible)
            return;
        if (!this._backend.connected) {
            this._backend.start(true);
            return;
        }
        this._expanded = true;
        // whatever Kushum was holding is shown in the "now" card
        if (this._attentionEvent)
            this._nowEvent = this._attentionEvent;
        this._clearAttention();
        this._snoozeRow.visible = false;
        this._menu.close();
        this._panelCard.body.style = `color: ${this._palette.fg};`;
        this._panelGreeting.text = 'Hi!';
        this._panelMessage.text = this._state?.title ?? '';
        this._renderHeader();
        this._renderNow();
        this._panel.opacity = 0;
        this._panel.show();
        this._refreshPanel().then(() => this._positionPanel());
        this._positionPanel();
        this._panel.set_scale(0.94, 0.94);
        this._panel.translation_y = this._panelAbove ? 10 : -10;
        afterAllocation(this._panelCard, () => this._panel.ease({opacity: 255, scale_x: 1, scale_y: 1, translation_y: 0,
            duration: 220, mode: Clutter.AnimationMode.EASE_OUT_QUAD, onComplete: () => this._panelCard.syncGlass()}));
        this._panelAnimator.play('curious');
        this._grabHelper.grab({actor: this._panelRoot, onUngrab: () => this.collapse(true, true)});
    }

    collapse(animate = true, fromUngrab = false) {
        if (!this._expanded)
            return;
        this._expanded = false;
        this._nowEvent = null;   // still listed under "Waiting for you" if unanswered
        if (!fromUngrab && this._grabHelper.isActorGrabbed(this._panelRoot))
            this._grabHelper.ungrab({actor: this._panelRoot});
        if (!animate) {
            this._panel.hide();
            return;
        }
        this._panel.ease({opacity: 0, scale_x: 0.96, scale_y: 0.96, translation_y: this._panelAbove ? 8 : -8,
            duration: 160, mode: Clutter.AnimationMode.EASE_IN_QUAD,
            onComplete: () => {
                if (!this._expanded)
                    this._panel.hide();
            }});
    }

    get expanded() {
        return this._expanded;
    }

    _positionPanel() {
        const [px, py] = [this._root.x, this._root.y];
        const [pw, ph] = this._pill.get_size();
        const m = this._monitorForPoint(px + pw / 2, py + ph / 2);
        const wa = Main.layoutManager.getWorkAreaForMonitor(m.index);
        const spaceAbove = py - wa.y - 14;
        const spaceBelow = wa.y + wa.height - (py + ph) - 14;
        this._panelAbove = spaceAbove >= spaceBelow;
        const maxH = Math.max(300, Math.min(720, (this._panelAbove ? spaceAbove : spaceBelow) - 8));
        // everything but the list has a fixed height; the list gets the rest
        const others = this._panelCard.get_preferred_height(-1)[1] - this._scroll.get_preferred_height(-1)[1];
        this._scroll.style = `max-height: ${Math.max(110, Math.round(maxH - others))}px;`;
        const [, , bw, bh0] = this._panelCard.get_preferred_size();
        const bh = Math.min(bh0, maxH);
        const x = Math.max(wa.x + 6, Math.min(px + pw / 2 - bw / 2, wa.x + wa.width - bw - 6));
        const y = this._panelAbove ? Math.max(wa.y + 6, py - bh - 12) : Math.min(py + ph + 12, wa.y + wa.height - bh - 6);
        this._panelRoot.set_position(Math.round(x), Math.round(y));
        this._panel.set_pivot_point(0.5, this._panelAbove ? 1 : 0);
        this._panelCard.syncGlass();
    }

    _queuePanelRefresh() {
        if (this._panelRefreshId)
            return;
        this._panelRefreshId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 250, () => {
            this._panelRefreshId = 0;
            if (this._expanded)
                this._refreshPanel().then(() => this._positionPanel());
            return GLib.SOURCE_REMOVE;
        });
    }

    _renderHeader() {
        const name = this._state?.companion_name || 'Kushum';
        const date = GLib.DateTime.new_now_local().format('%a %-d') ?? '';
        this._panelDate.clutter_text.set_markup(
            `${GLib.markup_escape_text(name, -1)}  <span alpha="45%">|</span>  ${GLib.markup_escape_text(date, -1)}`);
    }

    // the card under the header: what Kushum is holding, or what's next
    _renderNow() {
        const ev = this._nowEvent;
        const s = this._state;
        this._nowPrimary.destroy_all_children();
        this._nowActions.destroy_all_children();
        const primary = [];
        const secondary = [];
        let title, text, sub = '';
        if (ev && ev.type === 'reminder') {
            title = 'Kushum says';
            text = ev.message || '';
            if ((ev.actions || []).includes('start') && ev.project) {
                primary.push(textButton('Start', () => this._act(ev, 'start'), 'kushum-btn kushum-btn-primary',
                    'media-playback-start-symbolic'));
            }
            if ((ev.actions || []).includes('make_project') && ev.conversation) {
                primary.push(textButton('Make it a project', () => this._act(ev, 'make_project'),
                    'kushum-btn kushum-btn-primary', 'list-add-symbolic'));
            }
            secondary.push(textButton('Snooze', () => {
                this._snoozeRow.visible = !this._snoozeRow.visible;
                this._positionPanel();
            }, 'kushum-btn', 'alarm-symbolic'));
            secondary.push(textButton('Dismiss', () => this._act(ev, 'dismiss'), 'kushum-btn'));
        } else if (ev) {
            title = 'Kushum noticed';
            text = ev.message || '';
            for (const b of ev.buttons || []) {
                const btn = textButton(b.label, () => {
                    this._nowEvent = null;
                    this._backend.action(b.action, b.args || {}).then(() => this._queuePanelRefresh());
                }, b.primary ? 'kushum-btn kushum-btn-primary' : 'kushum-btn');
                (b.primary ? primary : secondary).push(btn);
            }
        } else if (s?.session) {
            title = `Working · ${elapsed(s.session.started_at)}`;
            text = s.session.project_name;
            sub = s.project?.next_action ? `Next: ${s.project.next_action}` : '';
            primary.push(textButton('Stop', () => this._backend.action('stop_session'), 'kushum-btn kushum-btn-primary',
                'media-playback-stop-symbolic'));
        } else if (s?.project) {
            title = 'Up next';
            text = s.project.name;
            sub = s.project.next_action ? `Next: ${s.project.next_action}` : '';
            primary.push(textButton('Start', () => {
                this.collapse();
                this._backend.action('start_project', {id: s.project.id});
            }, 'kushum-btn kushum-btn-primary', 'media-playback-start-symbolic'));
        } else {
            title = 'No projects yet';
            text = 'Add one, or capture it from ChatGPT, Claude or Gemini.';
            primary.push(textButton('Add Project', () => this._dashboard('new-project'), 'kushum-btn kushum-btn-primary',
                'list-add-symbolic'));
        }
        this._nowTitle.text = title;
        this._nowText.text = text;
        this._nowSub.text = sub;
        this._nowSub.visible = !!sub;
        // one primary action sits to the right (like "Join Meeting"); more go in the row below
        if (primary.length === 1) {
            this._nowPrimary.add_child(primary[0]);
        } else {
            for (const b of primary)
                this._nowActions.add_child(b);
        }
        for (const b of secondary)
            this._nowActions.add_child(b);
        this._nowPrimary.visible = this._nowPrimary.get_n_children() > 0;
        this._nowActions.visible = this._nowActions.get_n_children() > 0;
        if (!ev)
            this._snoozeRow.visible = false;
    }

    async _refreshPanel() {
        let data;
        try {
            data = await this._backend.getPanel();
        } catch (e) {
            this._panelMessage.text = `Could not load: ${e.message}`;
            return;
        }
        if (!this._expanded)
            return;
        this._panelGreeting.text = data.greeting;
        if (this._state)
            this._panelMessage.text = this._state.title;
        this._renderHeader();
        this._renderNow();
        const st = data.stats;
        this._statsLabel.text = `${st.in_progress} active · ${st.open_tasks} tasks · ${st.ideas} ideas · ${st.completed} done`;
        this._statsChip.visible = true;
        const S = this._sections;
        S.destroy_all_children();

        const pending = data.pending.filter(n => n.id !== this._nowEvent?.id);
        if (pending.length) {
            S.add_child(this._sectionTitle('Waiting for you'));
            for (const n of pending) {
                const row = new St.BoxLayout({style_class: 'kushum-row'});
                row.add_child(new St.Icon({icon_name: 'alarm-symbolic', style_class: 'kushum-row-icon'}));
                row.add_child(wrapLabel(n.message, 'kushum-row-title'));
                row.add_child(iconButton('appointment-soon-symbolic', 'Snooze', () =>
                    this._backend.action('snooze', {notification_id: n.id}).then(() => this._queuePanelRefresh())));
                row.add_child(iconButton('window-close-symbolic', 'Dismiss', () =>
                    this._backend.action('dismiss', {notification_id: n.id, quiet: true}).then(() => this._queuePanelRefresh())));
                S.add_child(row);
            }
        }

        const ch = data.chats;
        if (ch && ch.total) {
            S.add_child(this._sectionTitle(`New AI chats (${ch.total})`));
            for (const c of ch.items) {
                const row = new St.BoxLayout({style_class: 'kushum-row'});
                row.add_child(new St.Icon({icon_name: c.promising ? 'starred-symbolic' : 'chat-message-new-symbolic',
                    style_class: 'kushum-row-icon'}));
                const v = new St.BoxLayout({vertical: true, x_expand: true});
                v.add_child(wrapLabel(c.title, 'kushum-row-title'));
                v.add_child(new St.Label({text: `${c.platform_label} · ${c.when}${c.promising ? ' · looks like a project' : ''}`,
                    style_class: 'kushum-row-sub'}));
                row.add_child(v);
                row.add_child(iconButton('list-add-symbolic', 'Make it a project', () =>
                    this._backend.action('chat_to_project', {conversation_id: c.id}).then(() => this._queuePanelRefresh())));
                row.add_child(iconButton('web-browser-symbolic', 'Open in Firefox', () =>
                    this._backend.action('open_conversation', {conversation_id: c.id})));
                row.add_child(iconButton('window-close-symbolic', 'Not a project', () =>
                    this._backend.action('chat_ignore', {conversation_id: c.id}).then(() => this._queuePanelRefresh())));
                S.add_child(row);
            }
            if (ch.total > ch.items.length) {
                const more = new St.Button({style_class: 'kushum-link', x_align: Clutter.ActorAlign.START,
                    label: `See all ${ch.total} chats…`});
                more.connect('clicked', () => this._dashboard('chats'));
                S.add_child(more);
            }
        }

        S.add_child(this._sectionTitle('Active projects'));
        if (!data.projects.length)
            S.add_child(this._emptyRow('No projects yet. Tap “Add Project” or capture one from ChatGPT, Claude or Gemini.'));
        const session = this._state?.session;
        for (const p of data.projects) {
            const row = new St.BoxLayout({style_class: 'kushum-row kushum-project-row'});
            const dot = new St.Widget({style_class: 'kushum-status-dot', y_align: Clutter.ActorAlign.CENTER});
            dot.style = `background-color: ${STATUS_COLORS[p.status] ?? '#aaa'};`;
            row.add_child(dot);
            const txt = new St.BoxLayout({vertical: true, x_expand: true});
            const nameBtn = new St.Button({style_class: 'kushum-link', x_align: Clutter.ActorAlign.START,
                label: p.name});
            nameBtn.connect('clicked', () => this._dashboard('project', p.id));
            txt.add_child(nameBtn);
            const prio = p.priority >= 4 ? ' · Critical' : p.priority === 3 ? ' · High' : '';
            const meta = `${p.status_label}${prio} · ${p.next ? `Next: ${p.next}` : `idle ${p.idle}`}`;
            const metaLabel = new St.Label({text: meta, style_class: 'kushum-row-sub'});
            metaLabel.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
            txt.add_child(metaLabel);
            row.add_child(txt);
            if (session && session.project_id === p.id) {
                row.add_child(iconButton('media-playback-stop-symbolic', 'Stop working', () =>
                    this._backend.action('stop_session')));
            } else {
                row.add_child(iconButton('media-playback-start-symbolic', 'Start working', () => {
                    this.collapse();
                    this._backend.action('start_project', {id: p.id});
                }));
            }
            if (p.has_dir)
                row.add_child(iconButton('folder-open-symbolic', 'Open project folder', () => this._backend.action('open_dir', {id: p.id})));
            if (p.has_url)
                row.add_child(iconButton('web-browser-symbolic', 'Open conversation', () => this._backend.action('open_url', {id: p.id})));
            row.add_child(iconButton('object-select-symbolic', 'Mark project completed', () =>
                this._backend.action('complete_project', {id: p.id})));
            S.add_child(row);
        }

        if (data.tasks.length) {
            S.add_child(this._sectionTitle('Pending tasks'));
            for (const t of data.tasks) {
                const row = new St.BoxLayout({style_class: 'kushum-row'});
                const check = new St.Button({style_class: 'kushum-check', can_focus: true, accessible_name: 'Complete task',
                    y_align: Clutter.ActorAlign.START});
                check.connect('clicked', () => {
                    check.add_style_pseudo_class('checked');
                    this._backend.action('complete_task', {id: t.id}).then(() => this._queuePanelRefresh());
                });
                row.add_child(check);
                const v = new St.BoxLayout({vertical: true, x_expand: true});
                v.add_child(wrapLabel(t.title, 'kushum-row-title'));
                v.add_child(new St.Label({text: `${t.project}${t.due ? ` · due ${t.due}` : ''}`, style_class: 'kushum-row-sub'}));
                row.add_child(v);
                S.add_child(row);
            }
        }

        if (data.upcoming.length) {
            S.add_child(this._sectionTitle('Upcoming'));
            for (const u of data.upcoming) {
                const row = new St.BoxLayout({style_class: 'kushum-row'});
                row.add_child(new St.Icon({icon_name: 'x-office-calendar-symbolic', style_class: 'kushum-row-icon'}));
                row.add_child(wrapLabel(u.title, 'kushum-row-title'));
                row.add_child(new St.Label({text: u.when, style_class: 'kushum-row-sub', y_align: Clutter.ActorAlign.CENTER}));
                S.add_child(row);
            }
        }

        if (data.ideas.length) {
            S.add_child(this._sectionTitle('Recent ideas'));
            for (const i of data.ideas) {
                const row = new St.BoxLayout({style_class: 'kushum-row'});
                row.add_child(new St.Icon({icon_name: 'starred-symbolic', style_class: 'kushum-row-icon'}));
                row.add_child(wrapLabel(i.text + (i.project ? `  · ${i.project}` : ''), 'kushum-row-title'));
                S.add_child(row);
            }
        }
    }

    _sectionTitle(text) {
        return new St.Label({text: text.toUpperCase(), style_class: 'kushum-section-title'});
    }

    _emptyRow(text) {
        return wrapLabel(text, 'kushum-empty');
    }

    // ------------------------------------------------------------------
    // quick capture
    // ------------------------------------------------------------------
    quickCapture() {
        if (!this._backend.connected) {
            this._backend.start(true);
            return;
        }
        this.setHidden(false);
        this.collapse(false);
        this._captureCard.body.style = `color: ${this._palette.fg}; width: 380px;`;
        this._capture.opacity = 0;
        this._capture.show();
        const [, , bw, bh] = this._captureCard.get_preferred_size();
        const [px, py] = [this._root.x, this._root.y];
        const pw = this._pill.width;
        const m = this._monitorForPoint(px, py);
        const wa = Main.layoutManager.getWorkAreaForMonitor(m.index);
        const above = py - bh - 12 >= wa.y;
        const x = Math.max(wa.x + 6, Math.min(px + pw / 2 - bw / 2, wa.x + wa.width - bw - 6));
        this._captureRoot.set_position(Math.round(x), Math.round(above ? py - bh - 12 : py + this._pill.height + 12));
        afterAllocation(this._captureCard, () => this._capture.ease({opacity: 255, duration: 160,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD, onComplete: () => this._captureCard.syncGlass()}));
        this._captureGrab.grab({actor: this._captureRoot, focus: this._captureEntry.clutter_text,
            onUngrab: () => this._closeCapture(true)});
        this._captureEntry.clutter_text.grab_key_focus();
        this._animator.play('curious');
    }

    _closeCapture(fromUngrab = false) {
        if (!this._capture?.visible)
            return;
        if (!fromUngrab && this._captureGrab.isActorGrabbed(this._captureRoot))
            this._captureGrab.ungrab({actor: this._captureRoot});
        this._captureEntry.set_text('');
        this._capture.hide();
    }

    // ------------------------------------------------------------------
    // helpers
    // ------------------------------------------------------------------
    _dashboard(page, id = null) {
        this.collapse(false);
        const args = {page};
        if (id)
            args.id = id;
        this._backend.action('open_dashboard', args);
    }

    _startTop() {
        const s = this._state;
        if (s?.session) {
            this._backend.action('stop_session');
        } else if (s?.project) {
            this.collapse();
            this._backend.action('start_project', {id: s.project.id});
        } else {
            this._dashboard('new-project');
        }
    }

    _openTopDir() {
        const p = this._state?.project;
        if (p?.has_dir)
            this._backend.action('open_dir', {id: p.id});
        else
            this._dashboard('project', p?.id ?? null);
    }

    _after(ms, fn) {
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this._timers.delete(id);
            fn();
            return GLib.SOURCE_REMOVE;
        });
        this._timers.add(id);
    }

    // dev/test hooks
    debugMood(mood) {
        if (['attention', 'happy', 'celebrate', 'curious', 'wake_up'].includes(mood))
            this._animator.play(mood);
        else
            this._animator.setMood(mood);
        if (this._expanded)
            this._panelAnimator.setMood(mood);
    }

    get pillActor() {
        return this._pill;
    }

    destroy() {
        for (const id of this._timers)
            GLib.source_remove(id);
        this._timers.clear();
        this._clearAttentionTimers();
        for (const id of [this._clampId, this._panelRefreshId, this._unhideTimer]) {
            if (id)
                GLib.source_remove(id);
        }
        this._dragGrab?.dismiss();
        if (this._expanded && this._grabHelper.isActorGrabbed(this._panelRoot))
            this._grabHelper.ungrab({actor: this._panelRoot});
        if (this._capture.visible && this._captureGrab.isActorGrabbed(this._captureRoot))
            this._captureGrab.ungrab({actor: this._captureRoot});
        Main.layoutManager.disconnect(this._monitorsId);
        global.display.disconnect(this._workareasId);
        for (const id of this._settingsIds)
            this._settings.disconnect(id);
        if (this._colorId)
            this._interfaceSettings.disconnect(this._colorId);
        this._animator.destroy();
        this._panelAnimator.destroy();
        this._menuManager.removeMenu(this._menu);
        this._menu.destroy();
        for (const w of this._chrome) {
            Main.layoutManager.removeChrome(w);
            w.destroy();
        }
        this._chrome = [];
    }
}
