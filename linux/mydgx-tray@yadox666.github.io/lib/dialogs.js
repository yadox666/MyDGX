import Clutter from 'gi://Clutter';
import St from 'gi://St';

import * as Dialog from 'resource:///org/gnome/shell/ui/dialog.js';
import * as ModalDialog from 'resource:///org/gnome/shell/ui/modalDialog.js';

import {_, fmt} from './i18n.js';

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

const CATEGORY_LABELS = {
    general: _('General'),
    coding: _('Código'),
    cyber: _('Ciber'),
    writing: _('Redacción'),
    seo: _('SEO'),
    video: _('Vídeo'),
    research: _('Investigación'),
    design: _('Diseño'),
};

function vertical(children) {
    const box = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true});
    for (const child of children)
        box.add_child(child);
    return box;
}

function projectSlug(alias) {
    return alias.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 48);
}

/** Resolves to {active, alias, ids} or null when cancelled. */
export function pickCodingSession({agent, skills}) {
    return new Promise(resolve => {
        const dialog = new ModalDialog.ModalDialog({styleClass: 'mydgx-dialog mydgx-session-dialog', destroyOnClose: true});
        const selected = new Set(skills.filter(skill => agent.id === 'claude' ? skill.claude : skill.opencode).map(skill => skill.id));
        let category = '';
        let adjusting = false;
        let answered = false;
        const finish = value => {
            if (answered)
                return;
            answered = true;
            resolve(value);
        };
        const title = new St.Label({text: agent.title, style_class: 'mydgx-session-title'});
        const note = new St.Label({
            text: _('Los skills por defecto se cargan siempre. Marca aquí solo los skills de esta sesión.'),
            style_class: 'mydgx-dim mydgx-wrap',
        });
        note.clutter_text.line_wrap = true;
        const search = new St.Entry({hint_text: _('Buscar por nombre, autor, distribución o categoría'), can_focus: true, x_expand: true});
        const chips = new St.BoxLayout({style_class: 'mydgx-chip-row'});
        const list = vertical([]);
        const scroll = new St.ScrollView({style_class: 'mydgx-session-scroll', overlay_scrollbars: true, x_expand: true});
        if ('child' in scroll)
            scroll.child = list;
        else
            scroll.add_actor(list);
        const alias = new St.Entry({hint_text: _('Alias del proyecto'), can_focus: true, x_expand: true});
        const aliasHint = new St.Label({text: _('Workspace habitual'), style_class: 'mydgx-dim'});
        const count = new St.Label({text: '', style_class: 'mydgx-dim'});
        const categories = [...new Set(skills.flatMap(skill => skill.categories ?? []))].sort();

        function chip(id, label) {
            const button = new St.Button({label, toggle_mode: true, style_class: 'mydgx-chip', can_focus: true});
            button.connect('clicked', () => {
                if (adjusting)
                    return;
                adjusting = true;
                category = button.checked ? id : '';
                for (const child of chips.get_children())
                    child.checked = child === button && category === id;
                if (!category)
                    chips.get_children()[0].checked = true;
                adjusting = false;
                render();
            });
            return button;
        }
        chips.add_child(chip('', _('Todas')));
        chips.get_children()[0].checked = true;
        for (const name of categories)
            chips.add_child(chip(name, CATEGORY_LABELS[name] || name));

        function render() {
            for (const child of [...list.get_children()])
                child.destroy();
            const needle = search.text.trim().toLowerCase();
            const visible = skills.filter(skill => {
                if (category && !(skill.categories ?? []).includes(category))
                    return false;
                if (!needle)
                    return true;
                const haystack = [skill.id, skill.description, skill.collection_label, skill.collection_author,
                    skill.repository, skill.author, ...(skill.categories ?? [])].join(' ').toLowerCase();
                return haystack.includes(needle);
            });
            const groups = new Map();
            for (const skill of visible) {
                const label = skill.collection_label || _('Importación');
                if (!groups.has(label))
                    groups.set(label, {author: skill.collection_author || '', repository: skill.repository || '', skills: []});
                groups.get(label).skills.push(skill);
            }
            if (!groups.size)
                list.add_child(new St.Label({text: _('Ningún skill con ese filtro'), style_class: 'mydgx-dim'}));
            for (const [label, group] of groups) {
                const head = new St.Label({text: label, style_class: 'mydgx-session-group'});
                list.add_child(head);
                const meta = [group.author, group.repository].filter(Boolean).join(' · ');
                if (meta)
                    list.add_child(new St.Label({text: meta, style_class: 'mydgx-dim mydgx-wrap'}));
                for (const skill of group.skills) {
                    const row = new St.Button({toggle_mode: true, style_class: 'mydgx-skill-row', x_expand: true, can_focus: true});
                    row.checked = selected.has(skill.id);
                    const name = new St.Label({text: skill.id, style_class: 'mydgx-strong'});
                    const description = new St.Label({text: skill.description || '', style_class: 'mydgx-dim mydgx-wrap'});
                    description.clutter_text.line_wrap = true;
                    const tags = (skill.categories ?? []).map(name => CATEGORY_LABELS[name] || name).join(' · ');
                    const details = vertical([name, description, new St.Label({text: tags, style_class: 'mydgx-dim'})]);
                    if ('child' in row)
                        row.child = details;
                    else
                        row.set_child(details);
                    row.connect('clicked', () => {
                        if (row.checked)
                            selected.add(skill.id);
                        else
                            selected.delete(skill.id);
                        count.text = fmt(_('%d en esta sesión'), selected.size);
                    });
                    list.add_child(row);
                }
            }
            count.text = fmt(_('%d en esta sesión'), selected.size);
        }
        search.clutter_text.connect('text-changed', render);
        alias.clutter_text.connect('text-changed', () => {
            const slug = projectSlug(alias.text);
            aliasHint.text = slug ? `projects/${slug}` : _('Workspace habitual');
        });
        render();

        const body = vertical([title, note, search, chips, scroll, new St.BoxLayout({style_class: 'mydgx-alias-row'}), count]);
        const aliasRow = body.get_children()[5];
        aliasRow.add_child(alias);
        aliasRow.add_child(aliasHint);
        dialog.contentLayout.add_child(body);
        const accept = active => {
            finish({active, alias: alias.text.trim(), ids: [...selected]});
            dialog.close();
        };
        dialog.setButtons([
            {label: _('Cancelar'), key: Clutter.KEY_Escape, action: () => {
                finish(null);
                dialog.close();
            }},
            {label: _('Plan, solo lectura'), action: () => accept(false)},
            {label: _('Edición'), default: true, action: () => accept(true)},
        ]);
        dialog.connect('destroy', () => {
            open.delete(dialog);
            finish(null);
        });
        open.add(dialog);
        dialog.open();
        dialog.setInitialKeyFocus(search);
    });
}

export function closeAll() {
    for (const dialog of open)
        dialog.close();
    open.clear();
}
