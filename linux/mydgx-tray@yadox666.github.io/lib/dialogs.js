import Clutter from 'gi://Clutter';
import St from 'gi://St';

import * as Dialog from 'resource:///org/gnome/shell/ui/dialog.js';
import * as ModalDialog from 'resource:///org/gnome/shell/ui/modalDialog.js';

import {_} from './i18n.js';

const open = new Set();

function show({title, body, buttons}) {
    return new Promise(resolve => {
        const dialog = new ModalDialog.ModalDialog({styleClass: 'mydgx-dialog', destroyOnClose: true});
        const content = new Dialog.MessageDialogContent({title, description: body});
        dialog.contentLayout.add_child(content);
        let answered = false;
        const finish = value => {
            if (answered)
                return;
            answered = true;
            resolve(value);
        };
        dialog.setButtons(buttons.map(button => ({
            label: button.label,
            key: button.key,
            default: button.isDefault ?? false,
            action: () => {
                finish(button.value);
                dialog.close();
            },
        })));
        dialog.connect('destroy', () => {
            open.delete(dialog);
            finish(false);
        });
        open.add(dialog);
        dialog.open();
    });
}

/** Resolves to true only when the user picks the confirm button. */
export function confirm({title, body, confirmLabel}) {
    return show({
        title,
        body,
        buttons: [
            {label: _('Cancelar'), key: Clutter.KEY_Escape, value: false},
            {label: confirmLabel, value: true, isDefault: true},
        ],
    });
}

export function alert({title, body}) {
    return show({
        title,
        body,
        buttons: [{label: _('Aceptar'), key: Clutter.KEY_Escape, value: true, isDefault: true}],
    });
}

/** Resolves to the typed password, or null when cancelled. The text never leaves this dialog otherwise. */
export function promptPassword({title, body, confirmLabel}) {
    return new Promise(resolve => {
        const dialog = new ModalDialog.ModalDialog({styleClass: 'mydgx-dialog', destroyOnClose: true});
        const content = new Dialog.MessageDialogContent({title, description: body});
        const entry = new St.PasswordEntry({can_focus: true, x_expand: true});
        content.add_child(entry);
        dialog.contentLayout.add_child(content);
        let answered = false;
        const finish = value => {
            if (answered)
                return;
            answered = true;
            entry.text = '';
            resolve(value);
        };
        const accept = () => {
            const value = entry.text;
            finish(value ? value : null);
            dialog.close();
        };
        entry.clutter_text.connect('activate', accept);
        dialog.setButtons([
            {label: _('Cancelar'), key: Clutter.KEY_Escape, action: () => {
                finish(null);
                dialog.close();
            }},
            {label: confirmLabel, default: true, action: accept},
        ]);
        dialog.connect('destroy', () => {
            open.delete(dialog);
            finish(null);
        });
        open.add(dialog);
        dialog.open();
        dialog.setInitialKeyFocus(entry);
    });
}

export function closeAll() {
    for (const dialog of open)
        dialog.close();
    open.clear();
}
