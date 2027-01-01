import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import Shell from 'gi://Shell';

import * as AppFavorites from 'resource:///org/gnome/shell/ui/appFavorites.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {
    ENTER_SCALE,
    MOTION,
    _t,
    fitToWorkArea,
    motionDuration,
    pinnedStartApps,
    recentFiles,
} from './ui-logic.js';
import {appKey} from './keycaps.js';

// Animation length; 0 when the user turned animations off (reduced motion)
const motion = ms => motionDuration(ms, St.Settings.get().enable_animations);

// Preferred Start Menu size; shrunk to fit small work areas
const MENU_WIDTH = 620;
const MENU_HEIGHT = 520;
const FILES_COLUMN_WIDTH = 280;
const RECENT_FILES_SHOWN = 5;
// Looked up on disk, so files deleted since leave no gap in the list
const RECENT_FILES_CHECKED = 20;

const StartMenuPopup = GObject.registerClass(
class StartMenuPopup extends St.BoxLayout {
    _init(extension, spacesManager, intentBar) {
        super._init({
            style_class: 'axon-startmenu',
            vertical: true,
            reactive: true,
            visible: false,
        });
        this._open = false;
        this._fromKeyboard = false;

        this._extension = extension;
        this._spacesManager = spacesManager;
        this._intentBar = intentBar;
        this._appSystem = Shell.AppSystem.get_default();
        this._clickDismissId = null;
        this._recentCancellable = null;

        // If destroyed while visible, the stage handler would keep firing
        // against a dead actor on every click — disconnect it here.
        this.connect('destroy', () => {
            this._recentCancellable?.cancel();
            if (this._clickDismissId) {
                global.stage.disconnect(this._clickDismissId);
                this._clickDismissId = null;
            }
        });

        this._buildUI();
    }

    _buildUI() {
        // 1. Search Box at the top
        const searchContainer = new St.BoxLayout({
            style_class: 'axon-startmenu-search-container',
            vertical: false,
        });

        this._searchEntry = new St.Entry({
            style_class: 'axon-startmenu-search',
            hint_text: _t('Search apps, files or ask AI...'),
            can_focus: true,
            x_expand: true,
        });

        this._searchEntry.clutter_text.connect('key-press-event', (actor, event) => {
            const key = event.get_key_symbol();
            if (key === Clutter.KEY_Return || key === Clutter.KEY_KP_Enter) {
                this._onSubmitSearch();
                return Clutter.EVENT_STOP;
            }
            if (key === Clutter.KEY_Escape) {
                this.hide();
                return Clutter.EVENT_STOP;
            }
            if (key === Clutter.KEY_Down) {
                let firstRow = this._appsGrid.get_first_child();
                if (firstRow) {
                    let firstBtn = firstRow.get_first_child();
                    if (firstBtn) firstBtn.grab_key_focus();
                }
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });

        this._searchEntry.clutter_text.connect('text-changed', () => {
            this._onSearchChanged();
        });

        searchContainer.add_child(this._searchEntry);
        this.add_child(searchContainer);

        // 2. Main content area (split into Pinned Apps and Recent Files)
        const contentBox = new St.BoxLayout({
            style_class: 'axon-startmenu-content',
            vertical: false,
            x_expand: true,
            y_expand: true,
        });
        this.add_child(contentBox);

        // Left column: Pinned/All Apps
        this._appsColumn = new St.BoxLayout({
            style_class: 'axon-startmenu-apps-column',
            vertical: true,
            x_expand: true,
        });
        contentBox.add_child(this._appsColumn);

        const appsTitle = new St.Label({
            style_class: 'axon-startmenu-section-title',
            text: _t('Pinned Apps'),
        });
        this._appsColumn.add_child(appsTitle);

        this._appsGrid = new St.BoxLayout({
            style_class: 'axon-startmenu-apps-grid',
            vertical: true,
        });
        this._appsColumn.add_child(this._appsGrid);

        // Right column: Recent Files (queried from SQLite)
        this._filesColumn = new St.BoxLayout({
            style_class: 'axon-startmenu-files-column',
            vertical: true,
            width: FILES_COLUMN_WIDTH,
        });
        contentBox.add_child(this._filesColumn);

        const filesTitle = new St.Label({
            style_class: 'axon-startmenu-section-title',
            text: _t('Recent Files'),
        });
        this._filesColumn.add_child(filesTitle);

        this._filesList = new St.BoxLayout({
            style_class: 'axon-startmenu-files-list',
            vertical: true,
        });
        this._filesColumn.add_child(this._filesList);

        // 3. Bottom Profile & Power Menu
        const footer = new St.BoxLayout({
            style_class: 'axon-startmenu-footer',
            vertical: false,
        });
        this.add_child(footer);

        // User info
        const userBox = new St.BoxLayout({
            style_class: 'axon-startmenu-user',
            vertical: false,
            x_expand: true,
        });
        const userIcon = new St.Icon({
            icon_name: 'avatar-default-symbolic',
            icon_size: 24,
            style_class: 'axon-startmenu-avatar',
        });
        const userName = new St.Label({
            text: GLib.get_real_name() || GLib.get_user_name() || 'Axon User',
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'axon-startmenu-username',
        });
        userBox.add_child(userIcon);
        userBox.add_child(userName);
        footer.add_child(userBox);

        // Power actions
        const powerBox = new St.BoxLayout({
            style_class: 'axon-startmenu-power-box',
            vertical: false,
            style: 'spacing: 12px;',
        });

        const lockBtn = new St.Button({
            style_class: 'axon-startmenu-power-btn',
            child: new St.Icon({ icon_name: 'system-lock-screen-symbolic', icon_size: 16 }),
            can_focus: true,
            accessible_name: _t('Lock screen'),
        });
        lockBtn.connect('clicked', () => {
            this.hide();
            Gio.Subprocess.new(['xdg-screensaver', 'lock'], Gio.SubprocessFlags.NONE);
        });

        const restartBtn = new St.Button({
            style_class: 'axon-startmenu-power-btn',
            child: new St.Icon({ icon_name: 'system-reboot-symbolic', icon_size: 16 }),
            can_focus: true,
            accessible_name: _t('Restart'),
        });
        restartBtn.connect('clicked', () => {
            this.hide();
            Gio.Subprocess.new(['systemctl', 'reboot'], Gio.SubprocessFlags.NONE);
        });

        const shutdownBtn = new St.Button({
            style_class: 'axon-startmenu-power-btn',
            child: new St.Icon({ icon_name: 'system-shutdown-symbolic', icon_size: 16 }),
            can_focus: true,
            accessible_name: _t('Power off'),
        });
        shutdownBtn.connect('clicked', () => {
            this.hide();
            Gio.Subprocess.new(['systemctl', 'poweroff'], Gio.SubprocessFlags.NONE);
        });

        powerBox.add_child(lockBtn);
        powerBox.add_child(restartBtn);
        powerBox.add_child(shutdownBtn);
        footer.add_child(powerBox);

        Main.uiGroup.add_child(this);
    }

    /**
     * @param {boolean} [fromKeyboard] - opened with the Super key: a 50 ms
     *   fade only; from the dock button it grows out of the button
     */
    show(fromKeyboard = false) {
        // _open, not visible: visible stays true while closing, and a press
        // during the exit must reopen from wherever the menu is right now
        if (this._open) return;
        this._open = true;
        this.visible = true;

        this._searchEntry.set_text('');
        this._populatePinnedApps();
        this._populateRecentFiles();
        this._reposition();

        // Grows out of the dock button it came from, never from nothing.
        // A reopen mid-exit eases on from the current opacity and scale.
        this.set_pivot_point(0.0, 1.0);
        if (this.opacity === 255)
            this.set_opacity(0);
        this._fromKeyboard = fromKeyboard;
        if (fromKeyboard) {
            this.set_scale(1.0, 1.0);
        } else if (this.scale_x === 1.0) {
            this.set_scale(ENTER_SCALE, ENTER_SCALE);
        }
        this.ease({
            opacity: 255,
            scale_x: 1.0,
            scale_y: 1.0,
            duration: motion(fromKeyboard ? MOTION.keyboard : MOTION.enter),
            mode: Clutter.AnimationMode.EASE_OUT_QUINT,
        });

        this._searchEntry.grab_key_focus();

        if (!this._clickDismissId) {
            this._clickDismissId = global.stage.connect('button-press-event', (actor, event) => {
                if (!this.contains(event.get_source())) {
                    this.hide();
                }
                return Clutter.EVENT_PROPAGATE;
            });
        }
    }

    hide() {
        if (!this._open) return;
        this._open = false;
        this._recentCancellable?.cancel();

        if (this._clickDismissId) {
            global.stage.disconnect(this._clickDismissId);
            this._clickDismissId = null;
        }

        // Leaves the way it came, faster than it arrived
        const scale = this._fromKeyboard ? 1.0 : ENTER_SCALE;
        this.ease({
            opacity: 0,
            scale_x: scale,
            scale_y: scale,
            duration: motion(this._fromKeyboard ? MOTION.keyboard : MOTION.exit),
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => {
                if (!this._open)
                    this.visible = false;
            },
        });
    }

    toggle(fromKeyboard = false) {
        if (this._open) {
            this.hide();
        } else {
            this.show(fromKeyboard);
        }
    }

    _reposition() {
        const monitor = Main.layoutManager.currentMonitor || Main.layoutManager.primaryMonitor;
        if (!monitor) return;

        // The taskbar sets struts, so the work area already excludes it
        const workArea = Main.layoutManager.getWorkAreaForMonitor(monitor.index);
        const {width, height} = fitToWorkArea(MENU_WIDTH, MENU_HEIGHT, workArea);
        this.set_size(width, height);
        this._filesColumn.width = Math.min(FILES_COLUMN_WIDTH, Math.floor(width * 0.42));

        // Bottom-left of the work area, floating just above the taskbar
        const x = workArea.x + 20;
        const y = workArea.y + workArea.height - height - 12;

        this.set_position(x, y);
    }

    _populatePinnedApps() {
        // Clear grid
        this._appsGrid.destroy_all_children();

        const defaultIds = [
            'axon-welcome.desktop',
            'axon-ai-panel.desktop',
            'axon-terminal.desktop',
            'axon-files.desktop',
            'org.axonos.Today.desktop',
            'axon-settings.desktop',
            'brave-browser.desktop',
            'org.gnome.Epiphany.desktop',
            'io.missioncenter.MissionCenter.desktop',
            'org.gnome.SystemMonitor.desktop',
        ];

        // The user's favourites (the apps pinned to the taskbar), or Axon's
        // defaults before they have pinned anything
        const favoriteIds = AppFavorites.getAppFavorites().getFavorites().map(app => app.get_id());
        const appIds = pinnedStartApps(favoriteIds, defaultIds,
            id => this._appSystem.lookup_app(id) !== null);
        if (appIds.length === 0) {
            this._appsGrid.add_child(new St.Label({
                text: _t('No pinned apps. Type to search all apps.'),
                style_class: 'axon-startmenu-no-files',
            }));
            return;
        }

        let row = new St.BoxLayout({ vertical: false, style: 'spacing: 10px;' });
        this._appsGrid.add_child(row);
        let count = 0;

        appIds.forEach(appId => {
            const app = this._appSystem.lookup_app(appId);
            if (!app) return;

            if (count > 0 && count % 3 === 0) {
                row = new St.BoxLayout({ vertical: false, style: 'spacing: 10px;' });
                this._appsGrid.add_child(row);
            }

            const btn = new St.Button({
                style_class: 'axon-startmenu-app-item',
                reactive: true,
                can_focus: true,
                x_expand: true,
            });

            const box = new St.BoxLayout({ vertical: true, x_align: Clutter.ActorAlign.CENTER });
            const icon = appKey(app);
            const label = new St.Label({
                text: app.get_name(),
                style_class: 'axon-startmenu-app-label',
                x_align: Clutter.ActorAlign.CENTER,
            });

            box.add_child(icon);
            box.add_child(label);
            btn.set_child(box);

            btn.connect('clicked', () => {
                this.hide();
                app.activate();
            });

            btn.connect('key-press-event', (actor, event) => {
                const key = event.get_key_symbol();
                const buttons = this._getAppButtons();
                const idx = buttons.indexOf(actor);
                if (idx < 0) return Clutter.EVENT_PROPAGATE;

                if (key === Clutter.KEY_Return || key === Clutter.KEY_KP_Enter) {
                    actor.activate();
                    return Clutter.EVENT_STOP;
                }

                let nextIndex = null;
                if (key === Clutter.KEY_Right || key === Clutter.KEY_Down) {
                    nextIndex = (idx + 1) % buttons.length;
                } else if (key === Clutter.KEY_Left || key === Clutter.KEY_Up) {
                    nextIndex = (idx - 1 + buttons.length) % buttons.length;
                }

                if (nextIndex !== null) {
                    buttons[nextIndex].grab_key_focus();
                    return Clutter.EVENT_STOP;
                }
                return Clutter.EVENT_PROPAGATE;
            });

            row.add_child(btn);
            count++;
        });
        // Fill the last row so its apps stay in the grid's columns
        const columns = 3;
        for (let i = count % columns; count > 0 && i > 0 && i < columns; i++)
            row.add_child(new St.Widget({x_expand: true}));
    }

    /**
     * Fill the list from the desktop's own record of opened files, which apps
     * and the file manager keep. Nothing here blocks the shell; closing or
     * reopening the menu cancels a read still under way.
     */
    _populateRecentFiles() {
        this._recentCancellable?.cancel();
        const cancellable = new Gio.Cancellable();
        this._recentCancellable = cancellable;
        this._filesList.destroy_all_children();

        // Settings → Privacy → File History
        const privacy = new Gio.Settings({schema_id: 'org.gnome.desktop.privacy'});
        if (!privacy.get_boolean('remember-recent-files')) {
            this._showNoRecentFiles();
            return;
        }

        const record = Gio.File.new_for_path(
            GLib.build_filenamev([GLib.get_user_data_dir(), 'recently-used.xbel']));
        record.load_contents_async(cancellable, (file, res) => {
            let uris = [];
            try {
                const [, bytes] = file.load_contents_finish(res);
                uris = this._parseRecentFiles(bytes);
            } catch (e) {
                if (cancellable.is_cancelled()) return;
                // No record yet is normal on a new account
                if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                    console.error('AxonStartMenu: could not read recent files:', e.message);
            }
            this._showRecentFiles(uris, cancellable);
        });
    }

    /** @returns {string[]} newest local file URIs in a recently-used.xbel record */
    _parseRecentFiles(bytes) {
        if (bytes.length === 0) return [];
        const bookmarks = new GLib.BookmarkFile();
        bookmarks.load_from_data(bytes);
        const entries = bookmarks.get_uris().map(uri => ({
            uri,
            modified: bookmarks.get_modified_date_time(uri).to_unix(),
            isPrivate: bookmarks.get_is_private(uri),
        }));
        return recentFiles(entries, RECENT_FILES_CHECKED);
    }

    /** Show the first of *uris* that still exist, once all were looked up. */
    _showRecentFiles(uris, cancellable) {
        const names = new Array(uris.length).fill(null);
        let pending = uris.length;
        const done = () => {
            const found = uris.map((uri, i) => ({uri, name: names[i]})).filter(f => f.name);
            for (const {uri, name} of found.slice(0, RECENT_FILES_SHOWN))
                this._addRecentFile(uri, name);
            if (found.length === 0)
                this._showNoRecentFiles();
        };
        if (pending === 0) {
            done();
            return;
        }
        uris.forEach((uri, i) => {
            Gio.File.new_for_uri(uri).query_info_async(
                'standard::display-name', Gio.FileQueryInfoFlags.NONE,
                GLib.PRIORITY_DEFAULT, cancellable, (file, res) => {
                    try {
                        names[i] = file.query_info_finish(res).get_display_name();
                    } catch {
                        // deleted, moved or unreadable: left out
                    }
                    pending--;
                    if (pending === 0 && !cancellable.is_cancelled())
                        done();
                });
        });
    }

    _addRecentFile(uri, name) {
        const btn = new St.Button({
            style_class: 'axon-startmenu-file-item',
            reactive: true,
            can_focus: true,
            accessible_name: name,
            x_expand: true,
        });
        const box = new St.BoxLayout({
            vertical: false,
            x_expand: true,
            x_align: Clutter.ActorAlign.START,
            style: 'spacing: 8px;',
        });
        const icon = new St.Icon({
            icon_name: 'document-open-symbolic',
            icon_size: 16,
            style_class: 'axon-startmenu-file-icon',
        });
        const label = new St.Label({
            text: name,
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'axon-startmenu-file-label',
        });

        box.add_child(icon);
        box.add_child(label);
        btn.set_child(box);

        btn.connect('clicked', () => {
            this.hide();
            try {
                Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1));
            } catch (e) {
                console.error('AxonStartMenu: could not open a recent file:', e.message);
            }
        });

        this._filesList.add_child(btn);
    }

    _showNoRecentFiles() {
        const label = new St.Label({
            text: _t('No recent files found.'),
            style_class: 'axon-startmenu-no-files',
        });
        this._filesList.add_child(label);
    }

    // Shell.AppSystem.get_installed() returns Gio.AppInfo objects, which have
    // no create_icon_texture()/activate(); map them to Shell.App.
    _installedApps() {
        return this._appSystem.get_installed()
            .filter(info => info.should_show())
            .map(info => this._appSystem.lookup_app(info.get_id()))
            .filter(app => app !== null);
    }

    _onSearchChanged() {
        const text = this._searchEntry.get_text().toLowerCase().trim();
        if (!text) {
            this._populatePinnedApps();
            return;
        }

        // Filter apps
        this._appsGrid.destroy_all_children();
        const apps = this._installedApps();
        let count = 0;
        let row = new St.BoxLayout({ vertical: false, style: 'spacing: 10px;' });
        this._appsGrid.add_child(row);

        apps.forEach(app => {
            const name = app.get_name().toLowerCase();
            const desc = (app.get_description() || '').toLowerCase();
            if (name.includes(text) || desc.includes(text)) {
                if (count > 0 && count % 3 === 0) {
                    row = new St.BoxLayout({ vertical: false, style: 'spacing: 10px;' });
                    this._appsGrid.add_child(row);
                }

                const btn = new St.Button({
                    style_class: 'axon-startmenu-app-item',
                    reactive: true,
                    can_focus: true,
                    x_expand: true,
                });

                const box = new St.BoxLayout({ vertical: true, x_align: Clutter.ActorAlign.CENTER });
                const icon = appKey(app);
                const label = new St.Label({
                    text: app.get_name(),
                    style_class: 'axon-startmenu-app-label',
                    x_align: Clutter.ActorAlign.CENTER,
                });

                box.add_child(icon);
                box.add_child(label);
                btn.set_child(box);

                btn.connect('clicked', () => {
                    this.hide();
                    app.activate();
                });

                btn.connect('key-press-event', (actor, event) => {
                    const key = event.get_key_symbol();
                    const buttons = this._getAppButtons();
                    const idx = buttons.indexOf(actor);
                    if (idx < 0) return Clutter.EVENT_PROPAGATE;

                    if (key === Clutter.KEY_Return || key === Clutter.KEY_KP_Enter) {
                        actor.activate();
                        return Clutter.EVENT_STOP;
                    }

                    let nextIndex = null;
                    if (key === Clutter.KEY_Right || key === Clutter.KEY_Down) {
                        nextIndex = (idx + 1) % buttons.length;
                    } else if (key === Clutter.KEY_Left || key === Clutter.KEY_Up) {
                        nextIndex = (idx - 1 + buttons.length) % buttons.length;
                    }

                    if (nextIndex !== null) {
                        buttons[nextIndex].grab_key_focus();
                        return Clutter.EVENT_STOP;
                    }
                    return Clutter.EVENT_PROPAGATE;
                });

                row.add_child(btn);
                count++;
            }
        });
    }

    _getAppButtons() {
        const buttons = [];
        for (const row of this._appsGrid.get_children()) {
            for (const child of row.get_children()) {
                if (child instanceof St.Button) {
                    buttons.push(child);
                }
            }
        }
        return buttons;
    }

    _onSubmitSearch() {
        const text = this._searchEntry.get_text().trim();
        if (!text) return;

        // If it matches an app name, run it
        const apps = this._installedApps();
        let matchedApp = null;
        for (const app of apps) {
            if (app.get_name().toLowerCase() === text.toLowerCase()) {
                matchedApp = app;
                break;
            }
        }

        if (matchedApp) {
            this.hide();
            matchedApp.activate();
        } else {
            // No app match, trigger AI Intent Bar
            this.hide();
            if (this._intentBar) {
                this._intentBar.show();
                this._intentBar._entry.set_text(text);
                this._intentBar._onSubmit();
            }
        }
    }
});

export default StartMenuPopup;
