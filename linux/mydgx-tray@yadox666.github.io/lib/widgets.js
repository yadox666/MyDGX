import Adw from 'gi://Adw';
import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Gtk from 'gi://Gtk?version=4.0';

import * as DevicePhoto from './devicephoto.js';
import * as Jobs from './jobs.js';
import {_} from './i18n.js';

// GTK widgets shared by Preferences and the setup assistant (never imported by GNOME Shell).

/** Photo (or symbolic icon) of the detected device, as DevicePhoto/ProfileThumbnail on macOS. */
export function deviceImage(extensionDir, connection, size) {
    const path = DevicePhoto.photoPath(extensionDir, connection);
    if (path) {
        const picture = Gtk.Picture.new_for_filename(path);
        picture.content_fit = Gtk.ContentFit.CONTAIN;
        picture.can_shrink = true;
        picture.set_size_request(size, size);
        return picture;
    }
    const icon = new Gtk.Image({icon_name: DevicePhoto.fallbackIcon(connection), pixel_size: Math.round(size * 0.7)});
    icon.set_size_request(size, size);
    return icon;
}

/** Progress of the background job for one profile; follows ~/.MyDGX/run/job.json. */
export class JobProgress {
    constructor(kinds, profileID) {
        this._kinds = kinds;
        this._profileID = profileID;
        this.row = new Adw.ActionRow({visible: false, title_lines: 2, subtitle_lines: 4});
        this._bar = new Gtk.ProgressBar({valign: Gtk.Align.CENTER, width_request: 140, show_text: true});
        this._log = new Gtk.Button({icon_name: 'text-x-generic-symbolic', valign: Gtk.Align.CENTER,
            css_classes: ['flat'], tooltip_text: _('Abrir registro')});
        this._cancel = new Gtk.Button({icon_name: 'process-stop-symbolic', valign: Gtk.Align.CENTER,
            css_classes: ['flat'], tooltip_text: _('Cancelar')});
        this.row.add_suffix(this._bar);
        this.row.add_suffix(this._log);
        this.row.add_suffix(this._cancel);
        this._log.connect('clicked', () => {
            if (this._job?.log)
                new Gtk.FileLauncher({file: Gio.File.new_for_path(this._job.log)}).launch(this.row.get_root(), null, null);
        });
        this._cancel.connect('clicked', () => Jobs.cancelJob().catch(() => {}));
        this._listeners = new Set();
        this.update(Jobs.readJob());
        this._stop = Jobs.watchJob(job => this.update(job));
        this.row.connect('destroy', () => this.destroy());
    }

    onChange(callback) {
        this._listeners.add(callback);
    }

    destroy() {
        this._stop?.();
        this._stop = null;
    }

    update(job) {
        this._job = job;
        const mine = job && this._kinds.includes(job.kind) && job.profileID === this._profileID;
        this.row.visible = Boolean(mine);
        if (mine) {
            const percent = Math.round((job.progress ?? 0) * 100);
            this._bar.fraction = Math.max(0, Math.min(1, job.progress ?? 0));
            this._bar.text = `${percent}%`;
            this._bar.visible = job.state === 'running' || job.state === 'done';
            this._cancel.visible = job.state === 'running';
            this._log.visible = Boolean(job.log);
            this.row.title = GLib.markup_escape_text(job.state === 'failed' ? _('Error') : (job.phase || Jobs.title(job.kind)), -1);
            this.row.subtitle = GLib.markup_escape_text(job.error ?? job.detail ?? '', -1);
            this.row.css_classes = job.state === 'failed' ? ['error'] : [];
        }
        for (const callback of this._listeners)
            callback(job);
    }
}
