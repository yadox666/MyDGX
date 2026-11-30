import GLib from 'gi://GLib';

import {_} from './i18n.js';

// Same photos and matching rules as DevicePhoto.swift. install.sh and `make pack` copy them from
// frontend/public/brand into images/; without them the symbolic icon below is used.
const PHOTOS = [
    [['asus', 'gx10'], 'asus-ascent-gx10.png'],
    [['lenovo', 'pgx'], 'lenovo-thinkstation-pgx.png'],
    [['dell', 'pro max', 'fcm1253'], 'dell-pro-max-gb10.png'],
    [['hp', 'zgx'], 'hp-zgx-nano.png'],
    [['nvidia', 'dgx spark'], 'dgx-spark.png'],
];

export function photoName(model, variant) {
    const evidence = `${variant ?? ''} ${model ?? ''}`.toLowerCase();
    for (const [needles, file] of PHOTOS) {
        if (needles.some(needle => evidence.includes(needle)))
            return file;
    }
    return null;
}

/** Absolute path of the device photo, or null when the profile should show `fallbackIcon`. */
export function photoPath(extensionDir, connection) {
    const model = connection.detectedDeviceModel;
    const variant = connection.detectedDeviceVariant;
    if (connection.kind === 'axforge' && !model && !variant)
        return null;
    const name = photoName(model, variant);
    if (!name || !extensionDir)
        return null;
    const path = GLib.build_filenamev([extensionDir, 'images', name]);
    return GLib.file_test(path, GLib.FileTest.IS_REGULAR) ? path : null;
}

export function fallbackIcon(connection) {
    switch (connection.kind) {
    case 'axforge': return 'weather-overcast-symbolic';
    case 'remote': return 'network-workgroup-symbolic';
    case 'local': return 'computer-symbolic';
    default: return 'network-server-symbolic';
    }
}

export function displayName(connection) {
    const model = (connection.detectedDeviceModel ?? '').trim();
    if (model)
        return model;
    return connection.kind === 'axforge' ? _('Instancia AxForge') : _('Modelo pendiente de detectar');
}
