/** @odoo-module **/

/**
 * Affectation des chèques à une destination — l'écran du comptable.
 *
 * Les chèques cochés dans la liste arrivent ici avec, pour chacun, une
 * destination proposée et sa raison. On choisit une destination en haut :
 * elle va aux chèques cochés ; si rien n'est coché, à ceux qui n'en ont pas
 * encore — jamais à un chèque déjà servi, qu'il faut cocher pour changer.
 * Rien n'est écrit avant « Appliquer ». Les règles (droits, chèque remis,
 * changement simultané) sont celles du serveur (`secretariat.cheque.routing`).
 */

import { Component, onWillStart, useExternalListener, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const MODEL = "secretariat.cheque.routing";
const NONE = 0;

/** Recherche sans tenir compte de la casse ni des accents. */
const plain = (value) =>
    String(value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();

const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`;

export class ChequeRouting extends Component {
    static template = "ivorycocoa_secretariat.ChequeRouting";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            destinations: [], rows: [], currencies: {}, canRemember: false,
            query: "", filter: "all", groupBy: "supplier",
            remember: false, saving: false,
        });
        this.lastTicked = null;
        onWillStart(() => this.load());
        useExternalListener(window, "keydown", (ev) => this.onKeydown(ev));
    }

    async load() {
        const { check_ids, origin_id } = this.props.action.params || {};
        const data = await this.orm.call(MODEL, "load", [check_ids || [], origin_id || false]);
        this.state.destinations = data.destinations;
        this.state.currencies = data.currencies;
        this.state.canRemember = data.can_remember;
        this.state.rows = data.rows.map((row) => {
            const current = row.current_id || NONE;
            const sure = row.suggestion && row.suggestion.level === "sure";
            let to = current;
            if (!row.lock && !current) {
                to = data.origin_id || (sure ? row.suggestion.id : NONE);
            }
            return {
                ...row, current, to, ticked: false, problem: "",
                search: plain([row.number, row.beneficiary, row.supplier, row.request,
                    row.bank, row.amount, row.amount_display].join(" ")),
            };
        });
    }

    // ------------------------------------------------------------------
    // Lecture
    // ------------------------------------------------------------------
    isChanged(row) {
        return !row.lock && row.to !== row.current;
    }
    /** La destination choisie contredit une suggestion sûre. */
    isUnusual(row) {
        return !row.lock && row.to !== NONE && Boolean(row.suggestion)
            && row.suggestion.level === "sure" && row.suggestion.id !== row.to;
    }
    hasOpenSuggestion(row) {
        return !row.lock && row.to === NONE && Boolean(row.suggestion);
    }
    matches(row, filter) {
        switch (filter) {
            case "todo": return !row.lock && row.to === NONE;
            case "changed": return this.isChanged(row);
            case "unusual": return this.isUnusual(row);
            default: return true;
        }
    }
    get filters() {
        const count = (key) => this.state.rows.filter((r) => this.matches(r, key)).length;
        return [
            { key: "all", label: "Tous", count: this.state.rows.length },
            { key: "todo", label: "Sans destination", count: count("todo") },
            { key: "changed", label: "À enregistrer", count: count("changed") },
            { key: "unusual", label: "Inhabituels", count: count("unusual") },
        ].filter((f) => f.key === "all" || f.count || f.key === this.state.filter);
    }
    get visibleRows() {
        const words = plain(this.state.query).split(/\s+/).filter(Boolean);
        return this.state.rows.filter((row) => this.matches(row, this.state.filter)
            && words.every((word) => row.search.includes(word)));
    }
    get groups() {
        const by = this.state.groupBy;
        const groups = new Map();
        for (const row of this.visibleRows) {
            const key = by === "supplier" ? row.supplier_id : by === "request" ? row.request_id : 0;
            if (!groups.has(key)) {
                groups.set(key, {
                    key, rows: [],
                    label: by === "supplier" ? row.supplier : by === "request" ? row.request : "",
                });
            }
            groups.get(key).rows.push(row);
        }
        return [...groups.values()];
    }
    /** Chèques que le prochain choix de destination concerne. */
    get targets() {
        const open = this.state.rows.filter((r) => !r.lock);
        const ticked = open.filter((r) => r.ticked);
        if (ticked.length || open.length === 1) {
            return ticked.length ? ticked : open;
        }
        return this.visibleRows.filter((r) => !r.lock && r.to === NONE);
    }
    get tickedCount() {
        return this.state.rows.filter((r) => r.ticked).length;
    }
    get changedRows() {
        return this.state.rows.filter((r) => this.isChanged(r));
    }
    get openSuggestions() {
        return this.visibleRows.filter((r) => this.hasOpenSuggestion(r));
    }
    get targetText() {
        const count = this.targets.length;
        if (!count) {
            return "Cochez les chèques dont la destination doit changer";
        }
        if (this.tickedCount) {
            return count > 1 ? `Envoyer les ${count} chèques cochés à` : "Envoyer le chèque coché à";
        }
        if (this.state.rows.length === 1) {
            return "Envoyer ce chèque à";
        }
        return count > 1
            ? `Envoyer les ${count} chèques sans destination à`
            : "Envoyer le chèque sans destination à";
    }
    get recap() {
        const lines = [];
        const add = (id, label) => {
            const rows = this.changedRows.filter((r) => r.to === id);
            if (rows.length) {
                lines.push({ id, label, count: rows.length, total: this.total(rows) });
            }
        };
        for (const destination of this.state.destinations) {
            add(destination.id, destination.name);
        }
        add(NONE, "Destination retirée");
        return lines;
    }
    get showCompanies() {
        return new Set(this.state.destinations.map((d) => d.company_id)).size > 1;
    }
    /** Fournisseurs dont le choix n'est pas encore une règle. */
    get rememberable() {
        const chosen = new Map();
        for (const row of this.changedRows) {
            if (row.to !== NONE && row.supplier_id) {
                const key = `${row.company_id}-${row.supplier_id}`;
                const entry = chosen.get(key) || { targets: new Set(), attached: row.attached_id };
                entry.targets.add(row.to);
                chosen.set(key, entry);
            }
        }
        return [...chosen.values()].filter(
            (e) => e.targets.size === 1 && !e.targets.has(e.attached)).length;
    }
    destinationsFor(row) {
        return this.state.destinations.filter((d) => d.company_id === row.company_id);
    }
    destinationName(id) {
        const found = this.state.destinations.find((d) => d.id === id);
        return found ? found.name : "";
    }
    count(rows) {
        return plural(rows.length, "chèque", "chèques");
    }
    total(rows) {
        const sums = new Map();
        for (const row of rows) {
            sums.set(row.currency_id, (sums.get(row.currency_id) || 0) + row.amount);
        }
        return [...sums].map(([id, sum]) => {
            const currency = this.state.currencies[id] || { symbol: "", position: "after", digits: 0 };
            const text = sum.toLocaleString("fr-FR", {
                minimumFractionDigits: currency.digits, maximumFractionDigits: currency.digits,
            });
            return currency.position === "before"
                ? `${currency.symbol} ${text}` : `${text} ${currency.symbol}`;
        }).join(" + ");
    }

    // ------------------------------------------------------------------
    // Choix
    // ------------------------------------------------------------------
    setDestination(row, id) {
        if (row.lock) {
            return;
        }
        const allowed = id === NONE || this.destinationsFor(row).some((d) => d.id === id);
        if (allowed) {
            row.to = id;
            row.problem = "";
        }
    }
    send(id) {
        for (const row of this.targets) {
            this.setDestination(row, id);
        }
        // Prêt pour le secrétariat suivant.
        for (const row of this.state.rows) {
            row.ticked = false;
        }
        this.lastTicked = null;
    }
    onSelectDestination(row, ev) {
        this.setDestination(row, Number(ev.target.value));
        // Destination d'une autre société refusée : l'écran suit la donnée.
        ev.target.value = String(row.to);
    }
    acceptSuggestion(row) {
        this.setDestination(row, row.suggestion.id);
    }
    acceptAll() {
        for (const row of this.openSuggestions) {
            this.acceptSuggestion(row);
        }
    }
    resetAll() {
        for (const row of this.state.rows) {
            row.to = row.current;
            row.problem = "";
        }
    }
    /** Maj + clic : tout ce qui est entre les deux cases. */
    tick(row, ev) {
        const value = ev.target.checked;
        const shown = this.groups.flatMap((g) => g.rows).filter((r) => !r.lock);
        const from = shown.findIndex((r) => r.id === this.lastTicked);
        const to = shown.indexOf(row);
        if (ev.shiftKey && from >= 0 && to >= 0) {
            for (const other of shown.slice(Math.min(from, to), Math.max(from, to) + 1)) {
                other.ticked = value;
            }
        }
        row.ticked = value;
        this.lastTicked = row.id;
    }
    openRows(rows) {
        return rows.filter((r) => !r.lock);
    }
    allTicked(rows) {
        const open = this.openRows(rows);
        return Boolean(open.length) && open.every((r) => r.ticked);
    }
    tickAll(rows, ev) {
        for (const row of this.openRows(rows)) {
            row.ticked = ev.target.checked;
        }
    }
    /** Touches 1 à 9 : destination ; 0 : aucune. */
    onKeydown(ev) {
        if (this.state.saving || ev.ctrlKey || ev.metaKey || ev.altKey
            || ev.target.closest?.("input:not([type=checkbox]), select, textarea, [contenteditable=true]")) {
            return;
        }
        if (!/^[0-9]$/.test(ev.key)) {
            return;
        }
        const destination = this.state.destinations[Number(ev.key) - 1];
        if (ev.key === "0" || destination) {
            ev.preventDefault();
            this.send(ev.key === "0" ? NONE : destination.id);
        }
    }

    // ------------------------------------------------------------------
    // Enregistrement
    // ------------------------------------------------------------------
    async apply() {
        const rows = this.changedRows;
        if (!rows.length || this.state.saving) {
            return;
        }
        this.state.saving = true;
        try {
            const result = await this.orm.call(MODEL, "apply", [
                rows.map((r) => ({ id: r.id, from: r.current, to: r.to })),
                Boolean(this.state.remember && this.rememberable),
            ]);
            this.notifyDone(result);
            if (!result.skipped.length) {
                await this.close();
                return;
            }
            // Ceux qui restent : relus, avec la raison du refus sur la ligne.
            await this.load();
            for (const skipped of result.skipped) {
                const row = this.state.rows.find((r) => r.id === skipped.id);
                if (row) {
                    row.problem = skipped.reason;
                }
            }
            this.state.filter = "all";
            this.notification.add(
                `${plural(result.skipped.length, "chèque n'a pas pu être affecté",
                    "chèques n'ont pas pu être affectés")} : la raison est sur la ligne.`,
                { type: "warning", sticky: true });
        } finally {
            this.state.saving = false;
        }
    }
    notifyDone(result) {
        if (!result.done) {
            return;
        }
        let message = plural(result.done, "chèque affecté.", "chèques affectés.");
        if (result.remembered.length) {
            message += ` Retenu pour ${plural(result.remembered.length, "fournisseur", "fournisseurs")}.`;
        }
        // Services de l'environnement : ceux du composant (useService) refusent
        // tout appel une fois la fenêtre fermée, or « Annuler » vient après.
        const { orm, action, notification } = this.env.services;
        const remove = notification.add(message, {
            type: "success",
            buttons: [{
                name: "Annuler",
                onClick: async () => {
                    remove();
                    const undone = await orm.call(MODEL, "apply", [result.undo, false]);
                    notification.add(
                        undone.skipped.length
                            ? `${undone.done} sur ${result.done} rétablis ; les autres ont changé depuis.`
                            : "Destinations précédentes rétablies.",
                        { type: undone.skipped.length ? "warning" : "info" });
                    await action.doAction({ type: "ir.actions.client", tag: "soft_reload" });
                },
            }],
        });
    }
    close() {
        return this.action.doAction({ type: "ir.actions.act_window_close" });
    }
}

registry.category("actions").add("secretariat_cheque_routing", ChequeRouting);
