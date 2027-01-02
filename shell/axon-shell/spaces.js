import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import Atk from 'gi://Atk';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import { safeCall, createProxyWithRetry, callWithRetry } from './dbus-helpers.js';
import {
    NEVER_ROUTE,
    askMessage,
    classificationDecision,
    cleanSpaces,
    motionDuration,
    movedMessage,
    parseClassification,
    removedSpace,
    reorderedSpaces,
    ruleDecision,
    ruleKeyFor,
    spaceAnnouncement,
    spaceChipState,
    windowSummary,
    MOTION,
    _t,
} from './ui-logic.js';
import { destroyNotifications, notify } from './notify.js';

// Animation length; 0 when the user turned animations off (reduced motion)
const motion = ms => motionDuration(ms, St.Settings.get().enable_animations);

// Wait this long before asking the AI for an OSD summary, so quick
// Super+1..9 presses don't each start a request.
const OSD_AI_SUMMARY_DELAY_MS = 600;

// ─── SpaceDefinition ──────────────────────────────────────────────────────────

class SpaceDefinition {
    constructor({ id, name, color = '#5189d6', appIds = [], lastActive = null }) {
        this.id = id;
        this.name = name;
        this.color = color;
        this.appIds = appIds;
        this.lastActive = lastActive;
    }

    toJSON() {
        return {
            id: this.id,
            name: this.name,
            color: this.color,
            appIds: this.appIds,
            lastActive: this.lastActive,
        };
    }
}

// ─── SpaceIndicator ───────────────────────────────────────────────────────────

const SpaceIndicator = GObject.registerClass(
class SpaceIndicator extends PanelMenu.Button {
    _init(extension) {
        super._init(0.0, 'Axon Space Indicator', false);

        this._extension = extension;

        const box = new St.BoxLayout({
            style_class: 'axon-space-indicator',
            vertical: false,
            x_align: Clutter.ActorAlign.CENTER,
            y_align: Clutter.ActorAlign.CENTER,
        });

        this._dot = new St.Label({
            style_class: 'axon-space-dot',
            text: '●',
            y_align: Clutter.ActorAlign.CENTER,
        });

        this._label = new St.Label({
            style_class: 'axon-space-label',
            text: _t('Space'),
            y_align: Clutter.ActorAlign.CENTER,
        });

        box.add_child(this._dot);
        box.add_child(this._label);
        this.add_child(box);
    }

    update(space) {
        if (!space) return;
        this._label.set_text(space.name);
        this._dot.set_style(`color: ${space.color};`);
    }
});

const ContextInterface = `
<node>
  <interface name="org.axonos.Context">
    <method name="SetActiveSpace">
      <arg type="s" name="space_name" direction="in"/>
      <arg type="b" name="success" direction="out"/>
    </method>
  </interface>
</node>
`;

const BrainInterface = `
<node>
  <interface name="org.axonos.Brain">
    <method name="ClassifyWindowFor">
      <arg type="s" name="title" direction="in"/>
      <arg type="s" name="wm_class" direction="in"/>
      <arg type="as" name="spaces" direction="in"/>
      <arg type="s" name="result_json" direction="out"/>
    </method>
    <method name="ClassifyWindowDetailed">
      <arg type="s" name="title" direction="in"/>
      <arg type="s" name="wm_class" direction="in"/>
      <arg type="s" name="result_json" direction="out"/>
    </method>
    <method name="Generate">
      <arg type="s" name="prompt" direction="in"/>
      <arg type="s" name="context" direction="in"/>
      <arg type="s" name="model" direction="in"/>
      <arg type="b" name="stream" direction="in"/>
      <arg type="s" name="response" direction="out"/>
    </method>
  </interface>
</node>
`;

const ContextProxy = Gio.DBusProxy.makeProxyWrapper(ContextInterface);
const BrainProxy = Gio.DBusProxy.makeProxyWrapper(BrainInterface);

// ─── SpaceStrip ───────────────────────────────────────────────────────────────

const MAX_CHIPS = 9; // Super+1…9

/**
 * Numbered Space chips for the taskbar: 1–9 like Super+1…9, with a dot for
 * a Space that has windows, a wider bar for one that wants attention and
 * distinct active / inactive / empty states (shape as well as colour).
 */
export class SpaceStrip {
    constructor(spacesManager) {
        this._manager = spacesManager;
        this._attention = new Set();
        this._signals = [];
        this._workspaceSignals = [];
        this._updateId = 0;
        this.actor = new St.BoxLayout({
            style_class: 'axon-space-strip',
            vertical: false,
            y_align: Clutter.ActorAlign.CENTER,
            accessible_name: _t('Spaces'),
        });
        this.actor.connect('destroy', () => {
            this.actor = null;
        });
        this._connect();
        this.update();
    }

    _connect() {
        const wm = global.workspace_manager;
        const display = global.display;
        const later = () => this._queueUpdate();
        this._signals.push([wm, wm.connect('active-workspace-changed', later)]);
        this._signals.push([wm, wm.connect('notify::n-workspaces', () => {
            this._connectWorkspaces();
            later();
        })]);
        const flag = (_d, window) => {
            this._attention.add(window);
            later();
        };
        this._signals.push([display, display.connect('window-demands-attention', flag)]);
        this._signals.push([display, display.connect('window-marked-urgent', flag)]);
        this._signals.push([display, display.connect('notify::focus-window', () => {
            if (display.focus_window && this._attention.delete(display.focus_window))
                later();
        })]);
        const settings = this._manager.getSettings();
        if (settings)
            this._signals.push([settings, settings.connect('changed::spaces', later)]);
        this._connectWorkspaces();
    }

    _connectWorkspaces() {
        for (const [ws, id] of this._workspaceSignals)
            ws.disconnect(id);
        this._workspaceSignals = [];
        const wm = global.workspace_manager;
        for (let i = 0; i < Math.min(wm.get_n_workspaces(), MAX_CHIPS); i++) {
            const ws = wm.get_workspace_by_index(i);
            for (const signal of ['window-added', 'window-removed'])
                this._workspaceSignals.push([ws, ws.connect(signal, () => this._queueUpdate())]);
        }
    }

    _queueUpdate() {
        if (this._updateId)
            return;
        this._updateId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._updateId = 0;
            this.update();
            return GLib.SOURCE_REMOVE;
        });
    }

    update() {
        if (!this.actor)
            return;
        this.actor.destroy_all_children();
        const wm = global.workspace_manager;
        const activeIndex = wm.get_active_workspace_index();
        this._manager.getSpaces().slice(0, MAX_CHIPS).forEach((space, i) => {
            const ws = i < wm.get_n_workspaces() ? wm.get_workspace_by_index(i) : null;
            const windows = ws ? ws.list_windows().filter(w => !w.is_skip_taskbar()) : [];
            const state = spaceChipState(i, space.name, i === activeIndex, windows.length,
                windows.some(w => this._attention.has(w)));
            const box = new St.BoxLayout({vertical: true, y_align: Clutter.ActorAlign.CENTER});
            box.add_child(new St.Label({
                text: state.number,
                style_class: 'axon-space-chip-number',
                x_align: Clutter.ActorAlign.CENTER,
            }));
            // Always present so every chip has the same height
            box.add_child(new St.Widget({
                style_class: `axon-space-chip-dot axon-space-chip-dot-${state.marker}`,
                x_align: Clutter.ActorAlign.CENTER,
            }));
            const chip = new St.Button({
                style_class: state.styleClasses.join(' '),
                child: box,
                can_focus: true,
                accessible_name: state.accessibleName,
            });
            chip.connect('clicked', () => this._manager.switchToSpace(i));
            this.actor.add_child(chip);
        });
    }

    destroy() {
        if (this._updateId) {
            GLib.source_remove(this._updateId);
            this._updateId = 0;
        }
        for (const [obj, id] of [...this._signals, ...this._workspaceSignals])
            obj.disconnect(id);
        this._signals = [];
        this._workspaceSignals = [];
        this._attention.clear();
        if (this.actor) {
            this.actor.destroy();
            this.actor = null;
        }
    }
}

// ─── SpacesManager ────────────────────────────────────────────────────────────

export default class SpacesManager {
    constructor(extension) {
        this._extension = extension;
        this._spaces = [];
        this._currentIndex = 0;
        this._indicator = null;
        this._workspaceChangedId = null;
        this._contextProxy = null;
        this._brainProxy = null;
        this._windowCreatedId = null;
        this._settings = null;
        this._spacesChangedId = 0;
        // Windows that closed while a classification or notification was pending
        this._goneWindows = new WeakSet();
        // Bumped on every Space switch so a slow AI summary for an older
        // switch is dropped
        this._osdGeneration = 0;
        this._stateDir = GLib.build_filenamev([GLib.get_home_dir(), '.axon']);
        this._stateFile = GLib.build_filenamev([this._stateDir, 'spaces.json']);
    }

    enable() {
        try {
            this._settings = this._extension.getSettings();
        } catch (e) {
            console.warn('AxonShell: no settings for Spaces, using defaults:', e.message);
        }
        this._ensureStateDir();
        this._loadState();
        this._followSettings();

        // Async init: synchronous proxy constructors block the compositor
        // while D-Bus activation starts the Python services.
        new ContextProxy(
            Gio.DBus.session,
            'org.axonos.Context',
            '/org/axonos/Context',
            (proxy, error) => {
                if (error) {
                    console.warn('AxonShell: could not create ContextProxy in spaces.js:', error.message);
                    return;
                }
                this._contextProxy = proxy;
                this._updateIndicator();
            }
        );

        new BrainProxy(
            Gio.DBus.session,
            'org.axonos.Brain',
            '/org/axonos/Brain',
            (proxy, error) => {
                if (error) {
                    console.warn('AxonShell: could not create BrainProxy in spaces.js:', error.message);
                    return;
                }
                this._brainProxy = proxy;
            }
        );

        this._indicator = new SpaceIndicator(this._extension);
        Main.panel.addToStatusArea('axon-space-indicator', this._indicator, 0, 'left');
        this._updateIndicator();

        this._workspaceChangedId = global.workspace_manager.connect(
            'active-workspace-changed',
            this._onWorkspaceChanged.bind(this)
        );

        // Listen for new windows to auto-classify and route
        this._windowCreatedId = global.display.connect('window-created', (display, window) => {
            try {
                this._whenShown(window, () => this._onWindowCreated(window));
            } catch (e) {
                console.warn('AxonShell: window-created hook error:', e.message);
            }
        });
    }

    // A Wayland app names its window only after creating it, so wait until
    // the window has drawn before asking what it is.
    _whenShown(window, callback) {
        const actor = window?.get_compositor_private();
        if (!actor) {
            callback();
            return;
        }
        const id = actor.connect('first-frame', () => {
            actor.disconnect(id);
            if (this._windowCreatedId)
                callback();
        });
    }

    disable() {
        if (this._workspaceChangedId) {
            global.workspace_manager.disconnect(this._workspaceChangedId);
            this._workspaceChangedId = null;
        }

        if (this._windowCreatedId) {
            global.display.disconnect(this._windowCreatedId);
            this._windowCreatedId = null;
        }

        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }

        if (this._spacesChangedId) {
            this._settings.disconnect(this._spacesChangedId);
            this._spacesChangedId = 0;
        }

        destroyNotifications();
        this._contextProxy = null;
        this._brainProxy = null;
        this._settings = null;
        this._saveState();
    }

    // ── The Spaces the user chose ──────────────────────────────────────────────

    _followSettings() {
        if (!this._settings) {
            if (this._spaces.length === 0)
                this._setSpaces([['Main', '']]);
            return;
        }
        const saved = this._spaces.map(s => [s.name, s.color]);
        const chosen = this._settings.get_user_value('spaces');
        if (!chosen && saved.length > 0) {
            const standard = this._settings.get_default_value('spaces').deepUnpack();
            if (saved.some(([name], i) => name !== standard[i]?.[0]))
                this._settings.set_value('spaces', new GLib.Variant('a(ss)', cleanSpaces(saved)));
        }
        this._setSpaces(this._settings.get_value('spaces').deepUnpack());
        this._spacesChangedId = this._settings.connect('changed::spaces', () => {
            const before = this._spaces.map(s => s.name);
            this._setSpaces(this._settings.get_value('spaces').deepUnpack());
            const after = this._spaces.map(s => s.name);
            const removed = removedSpace(before, after);
            if (removed >= 0)
                this._closeWorkspace(removed);
            this._fitWorkspaces();
            this._reorderWorkspaces(reorderedSpaces(before, after));
            this._onWorkspaceChanged();
        });
    }

    _setSpaces(pairs) {
        let wanted = cleanSpaces(pairs);
        if (wanted.length === 0)
            wanted = cleanSpaces(this._settings?.get_default_value('spaces').deepUnpack() ?? pairs);
        const known = new Map(this._spaces.map(s => [s.name, s]));
        this._spaces = wanted.map(([name, color]) => {
            const old = known.get(name);
            return new SpaceDefinition({
                id: old?.id ?? GLib.uuid_string_random(),
                name,
                color,
                appIds: old?.appIds ?? [],
                lastActive: old?.lastActive ?? null,
            });
        });
        this._currentIndex = Math.max(0, Math.min(this._currentIndex, this._spaces.length - 1));
        this._saveState();
    }

    // Move the windows of a removed Space to the one before it, so that the
    // windows of every later Space keep their Space
    _closeWorkspace(index) {
        const wm = global.workspace_manager;
        if (index >= wm.get_n_workspaces())
            return;
        const closed = wm.get_workspace_by_index(index);
        const target = wm.get_workspace_by_index(index > 0 ? index - 1 : 1);
        if (!target)
            return;
        for (const window of closed.list_windows()) {
            if (!window.is_on_all_workspaces())
                window.change_workspace(target);
        }
        if (closed.active)
            target.activate(global.get_current_time());
        wm.reorder_workspace(closed, wm.get_n_workspaces() - 1);
    }

    _reorderWorkspaces(order) {
        const wm = global.workspace_manager;
        order?.map(from => wm.get_workspace_by_index(from)).forEach((workspace, to) => {
            if (workspace)
                wm.reorder_workspace(workspace, to);
        });
    }

    _fitWorkspaces() {
        const preferences = new Gio.Settings({schema_id: 'org.gnome.desktop.wm.preferences'});
        preferences.set_int('num-workspaces', this._spaces.length);
    }

    getSettings() {
        return this._settings;
    }

    // ── State persistence ──────────────────────────────────────────────────────

    _ensureStateDir() {
        try {
            const dir = Gio.File.new_for_path(this._stateDir);
            if (!dir.query_exists(null)) {
                dir.make_directory_with_parents(null);
            }
        } catch (e) {
            console.warn('AxonShell: could not create ~/.axon directory:', e.message);
        }
    }

    _loadState() {
        try {
            const file = Gio.File.new_for_path(this._stateFile);
            if (!file.query_exists(null))
                return;

            const [ok, contents] = file.load_contents(null);
            if (!ok)
                return;

            const decoder = new TextDecoder('utf-8');
            const json = JSON.parse(decoder.decode(contents));

            if (Array.isArray(json.spaces) && json.spaces.length > 0) {
                this._spaces = json.spaces.map(s => new SpaceDefinition(s));
                this._currentIndex = typeof json.currentIndex === 'number'
                    ? Math.min(json.currentIndex, this._spaces.length - 1)
                    : 0;
            }
        } catch (e) {
            console.warn('AxonShell: failed to load spaces state:', e.message);
        }
    }

    saveState() {
        this._saveState();
    }

    _saveState() {
        try {
            const data = {
                currentIndex: this._currentIndex,
                spaces: this._spaces.map(s => s.toJSON()),
            };
            const json = JSON.stringify(data, null, 2);
            const file = Gio.File.new_for_path(this._stateFile);
            const encoder = new TextEncoder();
            const bytes = encoder.encode(json);
            file.replace_contents(
                bytes,
                null,
                false,
                Gio.FileCreateFlags.REPLACE_DESTINATION,
                null
            );
        } catch (e) {
            console.warn('AxonShell: failed to save spaces state:', e.message);
        }
    }

    // ── OSD overlay ───────────────────────────────────────────────────────────

    _showSpaceOSD(space, idx) {
        try {
            const monitor = Main.layoutManager.primaryMonitor;
            if (!monitor) return;

            const osd = new St.BoxLayout({
                style_class: 'axon-space-osd',
                vertical: true,
                x_align: Clutter.ActorAlign.CENTER,
                y_align: Clutter.ActorAlign.CENTER,
                reactive: false,
            });

            // The number stays in the text colour (a Space colour can be too
            // light to read on the popup); the colour is a swatch under it.
            const numberLabel = new St.Label({
                style_class: 'axon-space-osd-number',
                text: String(idx + 1),
                x_align: Clutter.ActorAlign.CENTER,
            });
            const swatch = new St.Widget({
                style_class: 'axon-space-osd-swatch',
                style: `background-color: ${space.color};`,
                x_align: Clutter.ActorAlign.CENTER,
            });

            const nameLabel = new St.Label({
                style_class: 'axon-space-osd-name',
                text: space.name,
                x_align: Clutter.ActorAlign.CENTER,
            });

            const indexLabel = new St.Label({
                style_class: 'axon-space-osd-index',
                text: _t('Space {number} of {total}', {number: idx + 1, total: this._spaces.length}),
                x_align: Clutter.ActorAlign.CENTER,
            });

            // Instant summary from the window list; the AI summary is opt-in
            let workspace = global.workspace_manager.get_workspace_by_index(idx);
            let windows = workspace
                ? workspace.list_windows().filter(w => !w.is_skip_taskbar())
                : [];

            const summaryLabel = new St.Label({
                style_class: 'axon-space-osd-summary',
                text: windowSummary(windows.map(w => this._appName(w))),
                x_align: Clutter.ActorAlign.CENTER,
            });

            osd.add_child(numberLabel);
            osd.add_child(swatch);
            osd.add_child(nameLabel);
            osd.add_child(indexLabel);
            osd.add_child(summaryLabel);

            // Screen readers (Orca) present a NOTIFICATION-role object when it
            // becomes showing, using its accessible name.
            try {
                osd.accessible_role = Atk.Role.NOTIFICATION;
                osd.accessible_name = spaceAnnouncement(space.name, windows.length);
            } catch (e) {
                // Accessibility metadata is best effort
            }

            let osdAlive = true;
            osd.connect('destroy', () => {
                osdAlive = false;
            });
            const generation = ++this._osdGeneration;
            const aiSummary = this._settings ? this._settings.get_boolean('osd-ai-summary') : false;
            if (aiSummary && windows.length > 0 && this._brainProxy) {
                GLib.timeout_add(GLib.PRIORITY_DEFAULT, OSD_AI_SUMMARY_DELAY_MS, () => {
                    if (!osdAlive || generation !== this._osdGeneration)
                        return GLib.SOURCE_REMOVE; // user switched again
                    this._requestAISummary(windows, text => {
                        if (osdAlive && generation === this._osdGeneration)
                            summaryLabel.set_text(text);
                    });
                    return GLib.SOURCE_REMOVE;
                });
            }

            // Measure after adding children; use a sensible fallback size
            const osdWidth = 320;
            const osdHeight = 180;

            osd.set_position(
                monitor.x + Math.floor((monitor.width - osdWidth) / 2),
                monitor.y + Math.floor((monitor.height - osdHeight) / 2)
            );

            osd.set_opacity(0);
            Main.uiGroup.add_child(osd);

            // Fade in
            // Space switches come from the keyboard: appear almost at once
            osd.ease({
                opacity: 255,
                duration: motion(MOTION.keyboard),
                mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            });

            // After 3500 ms, fade out and destroy
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 3500, () => {
                osd.ease({
                    opacity: 0,
                    duration: motion(MOTION.enter),
                    mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                    onComplete: () => {
                        try {
                            Main.uiGroup.remove_child(osd);
                            osd.destroy();
                        } catch (_e) {
                            // Already destroyed or removed
                        }
                    },
                });
                return GLib.SOURCE_REMOVE;
            });
        } catch (e) {
            console.warn('AxonShell: _showSpaceOSD error:', e.message);
        }
    }

    // Optional AI phrase for the OSD ("2 terminals and a browser").
    _requestAISummary(windows, onText) {
        const windowList = windows.map(w => {
            const title = w.get_title() || 'Unknown';
            const wmClass = w.get_wm_class() || 'Unknown';
            return `- Title: "${title}" (Class: "${wmClass}")`;
        }).join('\n');
        const prompt = `Summarize what the user is doing on this desktop workspace in a single short phrase (under 10 words, e.g., "3 terminals running, 2 browser tabs open"). Do not include markdown, quotes, formatting, or prefixes. Open windows:\n${windowList}`;
        callWithRetry(this._brainProxy, 'Generate', [prompt, '', '', false], (result, error) => {
            if (!error && result) {
                const text = String(result[0]).trim().replace(/^"|"$/g, '');
                if (text && !text.startsWith('[Error'))
                    onText(text);
            }
        }, 1);
    }

    // ── Workspace / space operations ───────────────────────────────────────────

    switchToSpace(idx) {
        if (idx < 0 || idx >= this._spaces.length) return;

        this._currentIndex = idx;
        this._spaces[idx].lastActive = new Date().toISOString();

        const workspaceManager = global.workspace_manager;

        // Ensure enough workspaces exist
        while (workspaceManager.get_n_workspaces() <= idx) {
            workspaceManager.append_new_workspace(false, global.get_current_time());
        }

        const workspace = workspaceManager.get_workspace_by_index(idx);
        if (workspace) {
            workspace.activate(global.get_current_time());
        }

        this._updateIndicator();
        this._saveState();
        // The OSD also carries the screen-reader announcement
        this._showSpaceOSD(this._spaces[idx], idx);
    }

    getSpaces() {
        return [...this._spaces];
    }

    getCurrentSpace() {
        return this._spaces[this._currentIndex] || this._spaces[0] || null;
    }

    // ── Internal ───────────────────────────────────────────────────────────────

    _onWorkspaceChanged() {
        const activeIndex = global.workspace_manager.get_active_workspace_index();
        if (activeIndex >= 0 && activeIndex < this._spaces.length) {
            this._currentIndex = activeIndex;
        } else if (activeIndex >= this._spaces.length) {
            // Workspace exists but no corresponding space; clamp to last
            this._currentIndex = this._spaces.length - 1;
        }
        this._updateIndicator();
    }

    _updateIndicator() {
        const currentSpace = this.getCurrentSpace();
        if (this._indicator) {
            this._indicator.update(currentSpace);
        }
        if (this._contextProxy && currentSpace) {
            this._contextProxy.SetActiveSpaceRemote(currentSpace.name, (result, error) => {
                if (error) {
                    // Silently ignore if context daemon is not running
                }
            });
        }
    }

    // ── Window routing ─────────────────────────────────────────────────────────

    _onWindowCreated(window) {
        // Only real app windows: no menus, tooltips, dialogs or panels
        if (!window || window.is_skip_taskbar() ||
            window.get_window_type() !== Meta.WindowType.NORMAL)
            return;
        window.connect('unmanaged', () => this._goneWindows.add(window));

        const enabled = this._settings ? this._settings.get_boolean('auto-route-windows') : true;
        const key = this._ruleKey(window);
        const byRule = ruleDecision(enabled, this._getRules(), key);
        if (byRule) {
            // A remembered rule is what the user asked for: move without a
            // notification, once the window has finished being created
            if (byRule.kind === 'move') {
                GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                    this._routeWindowToSpace(window, byRule.space, {key, quiet: true});
                    return GLib.SOURCE_REMOVE;
                });
            }
            return;
        }
        if (!this._brainProxy)
            return;

        const title = window.get_title() || 'None';
        const wmClass = window.get_wm_class() || 'None';
        const onReply = raw => {
            const {space, confidence} = parseClassification(raw);
            const decision = classificationDecision(space, confidence,
                this._spaces.map(s => s.name), this._spaceNameOf(window));
            if (decision.kind === 'move')
                this._routeWindowToSpace(window, decision.space, {key});
            else if (decision.kind === 'ask')
                this._askToRoute(window, decision.space, key);
        };
        const names = this._spaces.map(s => s.name);
        callWithRetry(this._brainProxy, 'ClassifyWindowFor', [title, wmClass, names], (result, error) => {
            if (!error && result) {
                onReply(result[0]);
                return;
            }
            callWithRetry(this._brainProxy, 'ClassifyWindowDetailed', [title, wmClass], (res, err) => {
                if (!err && res)
                    onReply(res[0]);
            }, 1);
        }, 1);
    }

    _ruleKey(window) {
        let appId = null;
        try {
            const app = Shell.WindowTracker.get_default().get_window_app(window);
            appId = app ? app.get_id() : null;
        } catch (_e) {
            // fall back to WM_CLASS
        }
        return ruleKeyFor(appId, window.get_wm_class());
    }

    _appName(window) {
        try {
            const app = Shell.WindowTracker.get_default().get_window_app(window);
            if (app)
                return app.get_name();
        } catch (_e) {
            // fall through
        }
        return window.get_wm_class() || window.get_title() || 'Window';
    }

    _getRules() {
        if (!this._settings)
            return {};
        try {
            return this._settings.get_value('space-rules').deepUnpack();
        } catch (_e) {
            return {};
        }
    }

    _setRule(key, value) {
        if (!key || !this._settings)
            return;
        const rules = this._getRules();
        rules[key] = value;
        this._settings.set_value('space-rules', new GLib.Variant('a{ss}', rules));
    }

    _spaceNameOf(window) {
        const ws = window.get_workspace();
        const space = ws ? this._spaces[ws.index()] : null;
        return space ? space.name : null;
    }

    _indexOfSpace(spaceName) {
        const wanted = String(spaceName).toLowerCase();
        return this._spaces.findIndex(s => s.name.toLowerCase() === wanted);
    }

    // Returns false when the window is gone or the index is invalid. The view
    // follows the window in use, or a newly opened app would seem to vanish.
    _moveWindowToIndex(window, idx) {
        if (idx < 0 || !window || this._goneWindows.has(window))
            return false;
        const workspaceManager = global.workspace_manager;
        while (workspaceManager.get_n_workspaces() <= idx)
            workspaceManager.append_new_workspace(false, global.get_current_time());
        const workspace = workspaceManager.get_workspace_by_index(idx);
        if (!workspace)
            return false;
        const inUse = window.has_focus();
        window.change_workspace(workspace);
        if (inUse)
            workspace.activate_with_focus(window, global.get_current_time());
        return true;
    }

    _routeWindowToSpace(window, spaceName, {key = '', quiet = false} = {}) {
        const targetIdx = this._indexOfSpace(spaceName);
        if (targetIdx === -1)
            return;
        const fromWs = window.get_workspace();
        const fromIdx = fromWs ? fromWs.index() : -1;
        if (!this._moveWindowToIndex(window, targetIdx))
            return;
        console.log(`AxonShell: Auto-routed window "${window.get_title()}" to Space ${spaceName} (Workspace ${targetIdx})`);
        if (quiet)
            return;

        const name = this._appName(window);
        const undo = () => this._moveWindowToIndex(window, fromIdx);
        notify(movedMessage(name, spaceName), _t('Axon moved this window to its Space.'), [
            {label: _t('Undo'), callback: undo},
            {label: _t('Always do this'), callback: () => this._setRule(key, spaceName)},
            {label: _t('Never move this app'), callback: () => {
                undo();
                this._setRule(key, NEVER_ROUTE);
            }},
        ]);
    }

    // Low confidence: ask instead of moving.
    _askToRoute(window, spaceName, key) {
        const move = () => this._routeWindowToSpace(window, spaceName, {key, quiet: true});
        notify(askMessage(this._appName(window), spaceName), 'Move it there?', [
            {label: _t('Move'), callback: move},
            {label: _t('Keep here'), callback: () => {}},
            {label: _t('Always do this'), callback: () => {
                this._setRule(key, spaceName);
                move();
            }},
        ]);
    }
}
