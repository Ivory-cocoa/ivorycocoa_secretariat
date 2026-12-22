/** @odoo-module **/

/**
 * Guichet de remise des chèques — l'écran guidé de la secrétaire dans Odoo.
 *
 * Cinq étapes : 1. le chèque · 2. la décharge signée (photocopie du
 * chèque, cachet du fournisseur, signature du coursier — à défaut de
 * cachet, photocopie de sa pièce d'identité) · 3. sa lecture et son
 * contrôle par l'IA · 4. qui le reçoit (cachet et identité préremplis par
 * la lecture, que la secrétaire compare à ce qu'on lui présente) · 5. la
 * confirmation. Un récapitulatif reste visible
 * à droite. Toutes les règles (droits, contrôle, justification,
 * décision selon la destination) sont celles du serveur
 * (`secretariat.cheque.desk`) : l'écran ne fait que guider.
 */

import { Component, onMounted, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const DESK = "secretariat.cheque.desk";
const DELIVERY = "secretariat.cheque.delivery";

/** Côté le plus long d'une photo envoyée : au-delà, elle est réduite ici
 *  (le serveur la réduit de toute façon à 2 000 px). */
const IMAGE_MAX_SIDE = 2600;
/** En dessous, les chiffres d'une page A4 deviennent difficiles à lire. */
const IMAGE_MIN_SIDE = 1000;
const ACCEPT = "application/pdf,image/jpeg,image/png,image/webp,image/heic,image/heif";

// Lettres ou chiffres au moins dans le numéro (même règle que le serveur).
const ID_MIN_CHARS = 5;
/** Types de pièce si le serveur ne les donne pas (il les donne toujours). */
const ID_KINDS = [
    { key: "cni", label: "CNI" }, { key: "passport", label: "Passeport" },
    { key: "consular_card", label: "Carte consulaire" }, { key: "residence_card", label: "Carte de séjour" },
    { key: "driving_licence", label: "Permis de conduire" },
    { key: "professional_card", label: "Carte professionnelle" }, { key: "other", label: "Autre pièce" },
];
/** Comparaison d'un numéro ou d'un nom sans tenir compte de la casse, des
 *  accents ni de la ponctuation. */
const plain = (value) => String(value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "")
    .toUpperCase().replace(/[^A-Z0-9]/g, "");

export const STEPS = [
    { n: 1, key: "cheque", label: "Le chèque", icon: "fa-search" },
    { n: 2, key: "discharge", label: "La décharge", icon: "fa-file-text-o" },
    { n: 3, key: "control", label: "Lecture et contrôle", icon: "fa-shield" },
    { n: 4, key: "recipient", label: "Qui le reçoit", icon: "fa-user" },
    { n: 5, key: "confirm", label: "Confirmation", icon: "fa-check" },
];

export const CHECKLIST = [
    { key: "copy", title: "Photocopie du chèque, en entier",
      text: "Numéro, montant, bénéficiaire et la ligne du bas lisibles. Le chèque original part avec le bénéficiaire." },
    { key: "stamp", title: "Cachet du fournisseur, apposé sur la feuille",
      text: "À l'encre, lisible. Pas de cachet : la photocopie de la pièce d'identité du coursier (numéro, nom et photo lisibles), sur la même feuille. Le cachet d'ICP sur le chèque ne compte pas." },
    { key: "signature", title: "Signature du coursier, au stylo",
      text: "Avec son nom et la date de remise. Les signatures reproduites par la photocopie (celle d'ICP sur le chèque, celle de la pièce d'identité) ne comptent pas." },
    { key: "clear", title: "Rien ne couvre le numéro ni le montant",
      text: "Écrire à côté ou en dessous du chèque, pas sur les chiffres." },
];

const SIGNATURE = {
    handwritten: { tone: "ok", text: "Ajoutée à la main" },
    unclear: { tone: "warn", text: "Douteuse : vérifiez la décharge de vos yeux" },
    copied: { tone: "bad", text: "Photocopiée : pas signée lors de la remise" },
    none: { tone: "bad", text: "Aucune signature de la personne" },
};

/** Cachet du fournisseur lu sur la décharge (état renvoyé par le serveur). */
const STAMP = {
    applied: { tone: "ok", text: "Apposé sur la décharge" },
    unclear: { tone: "warn", text: "Douteux : vérifiez la décharge de vos yeux" },
    copied: { tone: "bad", text: "Photocopié : pas apposé lors de la remise" },
    drawer: { tone: "bad", text: "Seul le cachet d'ICP (sur le chèque) est visible" },
    none: { tone: "bad", text: "Aucun cachet du fournisseur" },
};

function emptyRecipient(today) {
    return {
        // Le plus souvent, un coursier du fournisseur retire le chèque.
        mode: "proxy", name: "", idType: "cni", idNumber: "", phone: "", date: today || "",
        // La décharge porte le cachet du fournisseur (prérempli par la
        // lecture tant que la secrétaire n'a pas touché la case).
        stamp: false, stampTouched: false,
        // Coursier choisi parmi les coursiers habituels du fournisseur.
        courierId: null,
        // Identité lue sur la décharge (null : rien de lu, saisie à la main)
        // et « j'ai comparé avec la pièce présentée ».
        proposed: null, compared: false,
    };
}

function freshFlow(today) {
    return {
        step: 1,
        delivery: null,
        siblings: [],
        chosenIds: [],
        canAct: true,
        rules: { ai_active: false, discharge_required: true, total_display: "", count: 0, min_date: false,
            id_required_with_stamp: false, stamp_any_name: false,
            stamp_any_needs_courier: false },
        recipient: emptyRecipient(today),
        // Coursiers habituels du fournisseur (et ceux qui sont écartés), et
        // ce que le registre dit de la personne saisie (avant l'étape 5).
        couriers: [],
        courierStatus: null,
        checklist: { copy: false, stamp: false, signature: false, clear: false },
        files: [],
        check: null,
        checking: false,
        elapsed: 0,
        reason: "",
        note: "",
        acknowledged: false,
        done: null,
        submitted: { recipient: false },
        // « Qui le reçoit » validé (et confronté à la décharge).
        recipientDone: false,
    };
}

function readAsBase64(blob) {
    return new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
    });
}

function loadImage(blob) {
    return new Promise((resolve, reject) => {
        const url = URL.createObjectURL(blob);
        const img = new Image();
        img.onload = () => resolve({ img, url });
        img.onerror = () => {
            URL.revokeObjectURL(url);
            reject(new Error("image illisible"));
        };
        img.src = url;
    });
}

function canvasToBlob(canvas, quality) {
    return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", quality));
}

function humanSize(bytes) {
    if (bytes >= 1024 * 1024) {
        return `${(bytes / 1024 / 1024).toFixed(1).replace(".", ",")} Mo`;
    }
    return `${Math.max(1, Math.round(bytes / 1024))} Ko`;
}

export function errorMessage(error) {
    return (error && error.data && error.data.message) || (error && error.message) || String(error || "");
}

export class SecretariatChequeDesk extends Component {
    static template = "ivorycocoa_secretariat.ChequeDesk";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.STEPS = STEPS;
        this.CHECKLIST = CHECKLIST;
        this.ACCEPT = ACCEPT;
        this.searchRef = useRef("search");
        this.fileRef = useRef("fileInput");
        this.reasonRef = useRef("reason");
        this.nameRef = useRef("recipientName");
        this.state = useState({
            loading: true,
            overview: null,
            destinationId: false,
            query: "",
            filter: "all",
            results: { items: [], total: 0 },
            searching: false,
            selected: [],
            dragging: false,
            preview: null,
            busy: false,
            flow: freshFlow(""),
        });
        this._searchTimer = null;
        this._tick = null;
        this._searchSeq = 0;
        this._onPaste = (ev) => this.onPaste(ev);
        this._onKey = (ev) => this.onKeydown(ev);

        onWillStart(async () => {
            await this.loadOverview();
            await this.search();
            const params = (this.props.action && this.props.action.params) || {};
            const preset = params.delivery_id || (this.props.action && this.props.action.context
                && this.props.action.context.default_delivery_id);
            if (preset) {
                await this.chooseDelivery(preset, params.delivery_ids || []);
            }
        });
        onMounted(() => {
            document.addEventListener("paste", this._onPaste);
            document.addEventListener("keydown", this._onKey);
            this.focusSearch();
        });
        onWillUnmount(() => {
            document.removeEventListener("paste", this._onPaste);
            document.removeEventListener("keydown", this._onKey);
            clearTimeout(this._searchTimer);
            clearInterval(this._tick);
            this.releaseFiles(this.state.flow.files);
        });
    }

    // ------------------------------------------------------------------
    // Outils
    // ------------------------------------------------------------------
    get flow() {
        return this.state.flow;
    }

    get idKinds() {
        const kinds = this.state.overview && this.state.overview.id_kinds;
        return kinds && kinds.length ? kinds : ID_KINDS;
    }

    get today() {
        return (this.state.overview && this.state.overview.today) || "";
    }

    get limits() {
        return (this.state.overview && this.state.overview.limits)
            || { max_files: 4, max_file_mb: 12, reason_min: 10 };
    }

    async call(method, args, { quiet = false } = {}) {
        // L'erreur est montrée ici, puis relancée pour arrêter l'étape en cours.
        try {
            return await this.orm.call(DESK, method, args);
        } catch (error) {
            if (!quiet) {
                this.notification.add(errorMessage(error) || "Erreur du serveur.",
                    { type: "danger", sticky: true, title: "Guichet de remise" });
            }
            throw error;
        }
    }

    focusSearch() {
        if (this.flow.step === 1 && this.searchRef.el) {
            this.searchRef.el.focus();
        }
    }

    // ------------------------------------------------------------------
    // En-tête, recherche
    // ------------------------------------------------------------------
    async loadOverview() {
        try {
            this.state.overview = await this.call("desk_overview", []);
            if (!this.flow.recipient.date) {
                this.flow.recipient.date = this.state.overview.today;
            }
            if (this.state.overview.destinations.length === 1) {
                this.state.destinationId = this.state.overview.destinations[0].id;
            }
        } finally {
            this.state.loading = false;
        }
    }

    get destinations() {
        return (this.state.overview && this.state.overview.destinations) || [];
    }

    /** Destinations dont la personne reçoit les relances sans être secrétaire. */
    get alertOnly() {
        return (this.state.overview && this.state.overview.alert_only) || [];
    }

    get counters() {
        const scope = this.state.destinationId
            ? this.destinations.filter((d) => d.id === this.state.destinationId)
            : this.destinations;
        const sum = (key) => scope.reduce((total, d) => total + (d[key] || 0), 0);
        return {
            to_deliver: sum("to_deliver"),
            overdue: sum("overdue"),
            critical: sum("critical"),
            not_received: sum("not_received"),
            delivered_today: (this.state.overview && this.state.overview.delivered_today) || 0,
        };
    }

    get filters() {
        const c = this.counters;
        return [
            { key: "all", label: "À remettre", count: c.to_deliver },
            { key: "overdue", label: "En retard", count: c.overdue, tone: "warn" },
            { key: "critical", label: "Critiques", count: c.critical, tone: "bad" },
            { key: "not_received", label: "Pas encore reçus", count: c.not_received },
            { key: "today", label: "Remis aujourd'hui", count: c.delivered_today, tone: "ok" },
        ];
    }

    async search() {
        const seq = ++this._searchSeq;
        this.state.searching = true;
        try {
            const result = await this.call("desk_search", [
                this.state.destinationId || false, this.state.query, this.state.filter]);
            if (seq === this._searchSeq) {
                this.state.results = result;
                const visible = new Set(result.items.map((i) => i.id));
                this.state.selected = this.state.selected.filter((id) => visible.has(id));
            }
        } finally {
            if (seq === this._searchSeq) {
                this.state.searching = false;
            }
        }
    }

    onQueryInput(ev) {
        this.state.query = ev.target.value;
        clearTimeout(this._searchTimer);
        this._searchTimer = setTimeout(() => this.search(), 250);
    }

    async onQueryKeydown(ev) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            clearTimeout(this._searchTimer);
            await this.search();
            const items = this.state.results.items;
            // Douchette ou numéro complet : un seul chèque → on l'ouvre.
            if (items.length === 1 && this.state.filter !== "today") {
                await this.chooseDelivery(items[0].id);
            }
        } else if (ev.key === "Escape") {
            this.clearQuery();
        }
    }

    clearQuery() {
        this.state.query = "";
        this.search();
        this.focusSearch();
    }

    setFilter(key) {
        this.state.filter = key;
        this.state.selected = [];
        this.search();
    }

    async onDestinationChange(ev) {
        this.state.destinationId = parseInt(ev.target.value) || false;
        await this.search();
    }

    async refresh() {
        await this.loadOverview();
        await this.search();
    }

    toggleSelected(id) {
        const index = this.state.selected.indexOf(id);
        if (index >= 0) {
            this.state.selected.splice(index, 1);
        } else {
            this.state.selected.push(id);
        }
    }

    get selectableIds() {
        return this.state.results.items.filter((i) => i.state === "to_deliver" && !i.received).map((i) => i.id);
    }

    toggleAll() {
        const ids = this.selectableIds;
        this.state.selected = this.state.selected.length === ids.length ? [] : ids;
    }

    async acknowledge(ids) {
        if (!ids.length) {
            return;
        }
        this.state.busy = true;
        try {
            const result = await this.call("desk_acknowledge", [ids]);
            this.notification.add(
                result.count > 1 ? `${result.count} chèques reçus au secrétariat.`
                    : result.count ? "Chèque reçu au secrétariat." : "Déjà reçus.",
                { type: "success" });
            this.state.selected = [];
            await this.loadOverview();
            await this.search();
            if (this.flow.delivery && ids.includes(this.flow.delivery.id)) {
                const fresh = result.items.find((i) => i.id === this.flow.delivery.id);
                if (fresh) {
                    this.flow.delivery = fresh;
                }
            }
        } finally {
            this.state.busy = false;
        }
    }

    urgencyClass(item) {
        return {
            critical: "sec-desk__row--critical",
            alert: "sec-desk__row--alert",
        }[item.alert_level] || "";
    }

    ageLabel(item) {
        if (item.state === "delivered") {
            return item.recipient_name ? `Remis à ${item.recipient_name}` : "Remis";
        }
        if (!item.age_days) {
            return "Émis aujourd'hui";
        }
        return item.age_days === 1 ? "Depuis 1 jour" : `Depuis ${item.age_days} jours`;
    }

    // ------------------------------------------------------------------
    // Étapes
    // ------------------------------------------------------------------
    stepState(n) {
        const flow = this.flow;
        if (flow.done) {
            return "done";
        }
        if (n === flow.step) {
            return "current";
        }
        if (n === 3 && flow.step > 3 && !this.controlled) {
            return "skipped";
        }
        return n < flow.step ? "done" : "todo";
    }

    stepLabel(step) {
        if (step.n === 3 && this.flow.delivery && !this.flow.rules.ai_active) {
            return "Sans contrôle";
        }
        return step.label;
    }

    canReach(n) {
        const flow = this.flow;
        if (flow.done || flow.checking) {
            return false;
        }
        if (n === 1) {
            return true;
        }
        if (!flow.delivery || !flow.canAct) {
            return false;
        }
        if (n === 2) {
            return true;
        }
        if (n === 3) {
            return this.controlled;
        }
        if (!this.canLeaveControl) {
            return false;
        }
        if (n === 4) {
            return true;
        }
        // L'identité doit avoir été validée (et confrontée) par « Continuer ».
        return flow.recipientDone && !this.recipientErrors.length;
    }

    /** La décharge jointe passe par l'IA (active, et une décharge est jointe). */
    get needsControl() {
        return this.flow.rules.ai_active && this.flow.files.length > 0;
    }

    /** La décharge jointe a été lue par l'IA. */
    get controlled() {
        return this.needsControl && !!this.flow.check;
    }

    /** L'étape « Qui le reçoit » est ouverte : décharge jointe (ou
     *  facultative) et, si elle doit être contrôlée, ni refusée ni à reprendre. */
    get canLeaveControl() {
        if (!this.canLeaveDischarge) {
            return false;
        }
        if (!this.needsControl) {
            return true;
        }
        const decision = this.flow.check && this.flow.check.decision;
        return !!decision && decision !== "blocked" && decision !== "retake";
    }

    goStep(n) {
        if (n === this.flow.step || !this.canReach(n)) {
            return;
        }
        this.flow.step = n;
        if (n === 4) {
            // Retour sur l'identité : elle sera de nouveau confrontée.
            this.flow.recipientDone = false;
            this.flow.acknowledged = false;
        }
        if (n === 1) {
            setTimeout(() => this.focusSearch(), 0);
        }
    }

    async restart(force = false) {
        const flow = this.flow;
        const started = flow.delivery && !flow.done
            && (flow.files.length || flow.recipient.name || flow.check);
        if (started && !force) {
            this.dialog.add(ConfirmRestartDialog, { confirm: () => this.restart(true) });
            return;
        }
        this.releaseFiles(flow.files);
        clearInterval(this._tick);
        this.state.flow = freshFlow(this.today);
        await this.loadOverview();
        await this.search();
        setTimeout(() => this.focusSearch(), 0);
    }

    // Étape 1 → 2 : le chèque choisi, on passe à sa décharge ---------------
    async chooseDelivery(id, alsoIds = []) {
        if (this.flow.delivery && this.flow.delivery.id !== id && !this.flow.done
            && (this.flow.files.length || this.flow.check)) {
            this.dialog.add(ConfirmRestartDialog, {
                confirm: async () => {
                    await this.restart(true);
                    await this.chooseDelivery(id);
                },
            });
            return;
        }
        this.state.busy = true;
        try {
            const data = await this.call("desk_delivery", [id, alsoIds]);
            const flow = freshFlow(this.today);
            flow.delivery = data.delivery;
            flow.siblings = data.siblings;
            flow.couriers = data.couriers || [];
            flow.canAct = data.can_act;
            // Chèques du même bénéficiaire demandés ensemble (« Tout remettre »).
            const siblingIds = new Set(data.siblings.map((s) => s.id));
            flow.chosenIds = [data.delivery.id,
                ...alsoIds.filter((i) => i !== data.delivery.id && siblingIds.has(i))];
            if (data.delivery.state !== "to_deliver") {
                this.openForm(data.delivery.id);
                return;
            }
            this.releaseFiles(this.flow.files);
            this.state.flow = flow;
            await this.loadRules();
            this.flow.step = 2;
        } finally {
            this.state.busy = false;
        }
    }

    async loadRules() {
        const rules = await this.call("desk_rules", [this.flow.chosenIds]);
        this.flow.rules = rules;
        if (rules.min_date && this.flow.recipient.date && this.flow.recipient.date < rules.min_date) {
            this.flow.recipient.date = rules.min_date;
        }
    }

    get chosenItems() {
        const flow = this.flow;
        const all = [flow.delivery, ...flow.siblings].filter(Boolean);
        return all.filter((i) => flow.chosenIds.includes(i.id));
    }

    async toggleSibling(id) {
        const flow = this.flow;
        if (flow.check) {
            // La photo a été confrontée à un autre ensemble de chèques :
            // la décision est recalculée (ou la photo reprise).
            return this.toggleAfterCheck(id);
        }
        const index = flow.chosenIds.indexOf(id);
        if (index >= 0) {
            flow.chosenIds.splice(index, 1);
        } else {
            flow.chosenIds.push(id);
        }
        await this.loadRules();
    }

    // Étape 4 : qui le reçoit -----------------------------------------------
    get proposed() {
        return this.flow.recipient.proposed;
    }

    /** Reprend l'identité lue sur la décharge dans les cases que la
     *  secrétaire n'a pas remplies elle-même. */
    applyIdentity(read) {
        const r = this.flow.recipient;
        const previous = r.proposed;
        const next = read && (read.usable || read.name) ? read : null;
        r.proposed = next;
        r.compared = false;
        this.flow.recipientDone = false;
        if (!next) {
            return;
        }
        if (next.usable && (!r.idNumber.trim() || (previous && plain(r.idNumber) === plain(previous.number)))) {
            r.idNumber = next.number;
            if (next.kind) {
                r.idType = next.kind;
            }
        }
        if (next.name && (!r.name.trim() || (previous && plain(r.name) === plain(previous.name)))) {
            r.name = next.name;
        }
    }

    /** Le cachet lu préremplit la case, tant que la secrétaire n'y a pas touché. */
    applyStamp(read) {
        const r = this.flow.recipient;
        if (!r.stampTouched) {
            r.stamp = Boolean(read && read.proves);
        }
    }

    setStamp(value) {
        const r = this.flow.recipient;
        r.stamp = value;
        r.stampTouched = true;
        this.flow.recipientDone = false;
    }

    /** La pièce d'identité est exigée : pas de cachet, ou destination qui
     *  la veut à chaque remise. */
    get idRequired() {
        return !this.flow.recipient.stamp || Boolean(this.flow.rules.id_required_with_stamp);
    }

    /** « J'ai comparé avec la pièce présentée » : seulement quand une pièce
     *  est en jeu (exigée, ou un numéro saisi) et que la lecture a proposé
     *  quelque chose. */
    get needsCompare() {
        const r = this.flow.recipient;
        return Boolean(r.proposed) && (this.idRequired || Boolean((r.idNumber || "").trim()));
    }

    /** Le cachet lu sur la décharge (étape 3 et 4). */
    get stampRead() {
        const check = this.flow.check;
        const read = (check && check.stamp_read) || { state: "none" };
        const info = STAMP[read.state] || STAMP.none;
        let tone = info.tone;
        let text = info.text;
        if (read.courier_needed) {
            tone = "warn";
            text = "Au nom d'un autre que le bénéficiaire : accepté si le coursier est confirmé";
        } else if (read.name_waived) {
            tone = "warn";
            text = "Au nom d'un autre que le bénéficiaire : accepté pour cette destination";
        } else if (read.seen && read.name_result === "mismatch") {
            tone = "bad";
            text = "Au nom d'un autre que le bénéficiaire";
        } else if (read.state === "applied" && read.name_result === "unread") {
            tone = "warn";
            text = "Apposé, nom illisible : vérifiez-le de vos yeux";
        } else if (read.state === "applied" && read.name_result === "near") {
            text = "Apposé, nom approchant du bénéficiaire";
        }
        const icon = { ok: "fa-check-circle sec-desk__ok", warn: "fa-question-circle sec-desk__warn",
            bad: "fa-times-circle sec-desk__bad" }[tone];
        return { ...read, tone, text, icon, name: read.name || "", details: read.details || "" };
    }

    useReadName() {
        this.flow.recipient.name = this.proposed.name;
    }

    useReadId() {
        const r = this.flow.recipient;
        r.idNumber = this.proposed.number;
        if (this.proposed.kind) {
            r.idType = this.proposed.kind;
        }
    }

    /** D'où vient le numéro affiché : lu sur la décharge, corrigé, saisi. */
    get idOrigin() {
        const r = this.flow.recipient;
        if (!r.idNumber.trim()) {
            return null;
        }
        const read = this.proposed && this.proposed.usable ? this.proposed.number : "";
        if (!read) {
            return { tone: "manual", text: "saisi à la main" };
        }
        return plain(r.idNumber) === plain(read)
            ? { tone: "scan", text: "lu sur la décharge" }
            : { tone: "edited", text: "corrigé" };
    }

    get nameOrigin() {
        const r = this.flow.recipient;
        const read = (this.proposed && this.proposed.name) || "";
        if (!read || !r.name.trim()) {
            return null;
        }
        const source = this.proposed.name_source === "id" ? "lu sur la pièce" : "lu sur la décharge (manuscrit)";
        return plain(r.name) === plain(read) ? { tone: "scan", text: source } : { tone: "edited", text: "modifié" };
    }

    get noIdentityText() {
        const check = this.flow.check;
        if (check && check.decision_verdict === "unavailable") {
            return "La décharge n'a pas pu être lue pour l'instant : dites si elle porte le cachet du fournisseur, saisissez le nom de la personne et, sans cachet, sa pièce d'identité.";
        }
        if (!this.idRequired) {
            return "Le cachet du fournisseur tient lieu de pièce d'identité : saisissez le nom de la personne qui reçoit le chèque.";
        }
        return check && check.id_document_seen
            ? "Le numéro de la pièce d'identité est illisible sur la décharge : saisissez-le d'après la pièce présentée."
            : "La photocopie de la pièce d'identité n'a pas été trouvée sur la décharge : saisissez le nom et la pièce de la personne.";
    }

    useBeneficiaryName() {
        this.flow.recipient.name = (this.flow.delivery && this.flow.delivery.beneficiary) || "";
    }

    setRecipientMode(mode) {
        this.flow.recipient.mode = mode;
        if (mode === "proxy" && this.flow.delivery
            && this.flow.recipient.name === this.flow.delivery.beneficiary) {
            this.flow.recipient.name = "";
        }
    }

    get recipientErrors() {
        const r = this.flow.recipient;
        const errors = [];
        if ((r.name || "").trim().length < 3) {
            errors.push({ field: "name", text: "Nom et prénoms de la personne qui reçoit le chèque." });
        }
        const idChars = (r.idNumber || "").replace(/[^0-9A-Za-z]/g, "").length;
        if (this.idRequired && idChars < ID_MIN_CHARS) {
            errors.push({ field: "idNumber", text: r.stamp
                ? "Numéro de la pièce d'identité : la destination l'exige même avec le cachet du fournisseur."
                : "Sans cachet du fournisseur, le numéro de la pièce d'identité est exigé : il figure sur la pièce présentée et sur la décharge." });
        } else if (!this.idRequired && idChars && idChars < ID_MIN_CHARS) {
            errors.push({ field: "idNumber", text: "Numéro incomplet : complétez-le ou laissez-le vide (le cachet suffit)." });
        }
        if (this.needsCompare && !r.compared) {
            errors.push({ field: "compared", text: "Comparez avec la pièce présentée, puis cochez la case." });
        }
        if (!r.date) {
            errors.push({ field: "date", text: "Date de remise." });
        } else if (this.today && r.date > this.today) {
            errors.push({ field: "date", text: "La date de remise ne peut pas être dans le futur." });
        } else if (this.flow.rules.min_date && r.date < this.flow.rules.min_date) {
            errors.push({ field: "date", text: "La date de remise précède l'émission du chèque." });
        }
        return errors;
    }

    get recipientWarnings() {
        const r = this.flow.recipient;
        const warnings = [];
        const digits = (r.phone || "").replace(/\D/g, "");
        if (r.phone && digits.length < 8) {
            warnings.push("Numéro de téléphone incomplet ?");
        }
        return warnings;
    }

    fieldError(field) {
        if (!this.flow.submitted.recipient) {
            return "";
        }
        const error = this.recipientErrors.find((e) => e.field === field);
        return error ? error.text : "";
    }

    async recipientNext() {
        const flow = this.flow;
        flow.submitted.recipient = true;
        if (this.recipientErrors.length) {
            return;
        }
        // Registre des coursiers : écarté → la remise sera refusée ; à
        // confirmer et sans cachet → vigilance, le Responsable sera averti.
        this.state.busy = true;
        try {
            const r = flow.recipient;
            flow.courierStatus = await this.call("desk_courier_status", [
                flow.chosenIds, r.name.trim(), (r.phone || "").trim(), this.idNumberValue,
                Boolean(r.stamp), this.chosenCourier ? this.chosenCourier.id : null]);
        } finally {
            this.state.busy = false;
        }
        if (flow.courierStatus.blocked) {
            this.notification.add(flow.courierStatus.message, { type: "danger", sticky: true });
            return;
        }
        if (this.controlled) {
            // La pièce validée est confrontée à celle lue sur la décharge :
            // la décision finale (justification ou non) en tient compte.
            this.state.busy = true;
            try {
                // Avec la personne : une destination peut n'accepter un
                // cachet à un autre nom qu'avec un coursier confirmé.
                flow.check = await this.call("desk_check_decision",
                    [flow.check.id, flow.chosenIds, this.idNumberValue, flow.recipient.stamp,
                        flow.recipient.name.trim(), (flow.recipient.phone || "").trim(),
                        this.chosenCourier ? this.chosenCourier.id : null]);
            } finally {
                this.state.busy = false;
            }
        }
        flow.recipientDone = true;
        flow.step = 5;
        if (this.decision === "reason") {
            setTimeout(() => this.reasonRef.el && this.reasonRef.el.focus(), 0);
        }
    }

    // Coursiers habituels -----------------------------------------------
    get usualCouriers() {
        return (this.flow.couriers || []).filter((c) => c.state !== "blocked");
    }

    get blockedCouriers() {
        return (this.flow.couriers || []).filter((c) => c.state === "blocked");
    }

    /** Le coursier choisi (ou dont le nom est saisi tel quel), tant que
     *  le nom saisi est encore le sien. */
    get chosenCourier() {
        const r = this.flow.recipient;
        const usual = this.usualCouriers;
        const typed = plain(r.name);
        if (!typed) {
            return null;
        }
        const chosen = usual.find((c) => c.id === r.courierId);
        if (chosen && plain(chosen.name) === typed) {
            return chosen;
        }
        const same = usual.filter((c) => plain(c.name) === typed);
        return same.length === 1 ? same[0] : null;
    }

    chooseCourier(courier) {
        const r = this.flow.recipient;
        r.courierId = courier.id;
        r.name = courier.name;
        if (courier.phone) {
            r.phone = courier.phone;
        }
        r.mode = courier.supplier_self ? "self" : "proxy";
        this.flow.courierStatus = null;
    }

    get courierVigilance() {
        const status = this.flow.courierStatus;
        return status && status.vigilance ? status.message : "";
    }

    recipientBack() {
        this.goStep(this.controlled ? 3 : 2);
    }

    /** « CNI CI0012345 » : le numéro précédé du type, comme le serveur. */
    get idNumberValue() {
        const r = this.flow.recipient;
        const number = (r.idNumber || "").trim();
        if (!number) {
            return "";
        }
        const kind = this.idKinds.find((k) => k.key === r.idType);
        return kind && kind.key !== "other" ? `${kind.label} ${number}` : number;
    }

    /** Pièce à confronter par le serveur : seulement une fois validée. */
    get idForDecision() {
        return this.flow.recipientDone ? this.idNumberValue : null;
    }

    /** Cachet annoncé, confronté par le serveur : seulement une fois validé. */
    get stampForDecision() {
        return this.flow.recipientDone ? this.flow.recipient.stamp : null;
    }

    // Étape 2 : la décharge ------------------------------------------------
    get checklistDone() {
        return Object.values(this.flow.checklist).filter(Boolean).length;
    }

    toggleChecklist(key) {
        this.flow.checklist[key] = !this.flow.checklist[key];
    }

    pickFiles() {
        if (this.fileRef.el) {
            this.fileRef.el.value = "";
            this.fileRef.el.click();
        }
    }

    onFileInput(ev) {
        this.addFiles([...(ev.target.files || [])]);
    }

    onDragOver(ev) {
        ev.preventDefault();
        this.state.dragging = true;
    }

    onDragLeave() {
        this.state.dragging = false;
    }

    onDrop(ev) {
        ev.preventDefault();
        this.state.dragging = false;
        this.addFiles([...((ev.dataTransfer && ev.dataTransfer.files) || [])]);
    }

    onPaste(ev) {
        if (this.flow.step !== 2 || this.flow.done) {
            return;
        }
        const files = [...((ev.clipboardData && ev.clipboardData.files) || [])];
        if (files.length) {
            ev.preventDefault();
            this.addFiles(files);
        }
    }

    onKeydown(ev) {
        if (ev.key === "Escape" && this.state.preview) {
            this.state.preview = null;
        }
    }

    async addFiles(list) {
        const flow = this.flow;
        const room = this.limits.max_files - flow.files.length;
        if (!list.length) {
            return;
        }
        if (room <= 0) {
            this.notification.add(`${this.limits.max_files} fichiers au plus par décharge.`, { type: "warning" });
            return;
        }
        if (list.length > room) {
            this.notification.add(`Seuls les ${room} premiers fichiers sont gardés.`, { type: "warning" });
        }
        this.state.busy = true;
        try {
            for (const file of list.slice(0, room)) {
                try {
                    const prepared = await this.prepareFile(file);
                    if (prepared) {
                        flow.files.push(prepared);
                    }
                } catch (error) {
                    this.notification.add(`« ${file.name} » : ${errorMessage(error)}`, { type: "danger" });
                }
            }
        } finally {
            this.state.busy = false;
        }
        this.invalidateCheck();
    }

    /** Prépare un fichier : PDF tel quel ; photo vérifiée, réduite si elle
     *  est très grande, convertie en JPEG si le format n'est pas courant. */
    async prepareFile(file) {
        const maxBytes = this.limits.max_file_mb * 1024 * 1024;
        const type = (file.type || "").toLowerCase();
        const name = file.name || "decharge";
        const isPdf = type === "application/pdf" || /\.pdf$/i.test(name);
        const key = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
        if (isPdf) {
            if (file.size > maxBytes) {
                throw new Error(`PDF trop lourd (${humanSize(file.size)}, ${this.limits.max_file_mb} Mo au plus). Scannez en 200 ou 300 ppp.`);
            }
            return {
                key, name, mimetype: "application/pdf", isPdf: true, size: file.size,
                data: await readAsBase64(file), url: URL.createObjectURL(file), warning: "",
            };
        }
        if (!type.startsWith("image/") && !/\.(jpe?g|png|webp|heic|heif)$/i.test(name)) {
            throw new Error("ni une photo ni un PDF.");
        }
        let loaded;
        try {
            loaded = await loadImage(file);
        } catch {
            throw new Error("ce navigateur ne sait pas lire cette image (HEIC ?). Enregistrez-la en JPEG ou en PDF.");
        }
        const { img, url } = loaded;
        const width = img.naturalWidth;
        const height = img.naturalHeight;
        const longest = Math.max(width, height);
        const common = ["image/jpeg", "image/png", "image/webp"].includes(type);
        let blob = file;
        let mimetype = type;
        let finalName = name;
        if (!common || longest > IMAGE_MAX_SIDE || file.size > 4 * 1024 * 1024) {
            const scale = Math.min(1, IMAGE_MAX_SIDE / longest);
            const canvas = document.createElement("canvas");
            canvas.width = Math.round(width * scale);
            canvas.height = Math.round(height * scale);
            const ctx = canvas.getContext("2d");
            ctx.fillStyle = "#ffffff";
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
            blob = await canvasToBlob(canvas, 0.9);
            if (!blob) {
                URL.revokeObjectURL(url);
                throw new Error("conversion impossible.");
            }
            mimetype = "image/jpeg";
            finalName = name.replace(/\.[^.]+$/, "") + ".jpg";
        }
        if (blob.size > maxBytes) {
            URL.revokeObjectURL(url);
            throw new Error(`photo trop lourde (${humanSize(blob.size)}).`);
        }
        const preview = blob === file ? url : URL.createObjectURL(blob);
        if (preview !== url) {
            URL.revokeObjectURL(url);
        }
        return {
            key, name: finalName, mimetype, isPdf: false, size: blob.size,
            data: await readAsBase64(blob), url: preview, width, height,
            warning: longest < IMAGE_MIN_SIDE
                ? `Image petite (${width} × ${height} px) : les chiffres risquent d'être illisibles. Scannez en 200 ppp au moins.`
                : "",
        };
    }

    removeFile(key) {
        const flow = this.flow;
        const index = flow.files.findIndex((f) => f.key === key);
        if (index >= 0) {
            this.releaseFiles(flow.files.splice(index, 1));
            this.invalidateCheck();
        }
    }

    releaseFiles(files) {
        for (const file of files || []) {
            if (file.url) {
                URL.revokeObjectURL(file.url);
            }
        }
    }

    invalidateCheck() {
        if (this.flow.check) {
            this.flow.check = null;
            this.flow.reason = "";
        }
        // Autre décharge : ce qui en avait été lu ne vaut plus. Ce que la
        // secrétaire a tapé elle-même reste.
        const r = this.flow.recipient;
        if (r.proposed) {
            if (plain(r.idNumber) === plain(r.proposed.number)) {
                r.idNumber = "";
            }
            if (plain(r.name) === plain(r.proposed.name)) {
                r.name = "";
            }
            r.proposed = null;
        }
        r.compared = false;
        if (!r.stampTouched) {
            r.stamp = false;
        }
        this.flow.recipientDone = false;
        this.flow.acknowledged = false;
    }

    openPreview(file) {
        if (file.isPdf) {
            window.open(file.url, "_blank");
            return;
        }
        this.state.preview = { url: file.url, name: file.name, zoom: false };
    }

    async printOdooForm() {
        const action = await this.orm.call(DELIVERY, "action_print_discharge_form", [this.flow.chosenIds]);
        await this.action.doAction(action);
    }

    get dischargeHint() {
        const flow = this.flow;
        if (flow.files.length) {
            return "";
        }
        return flow.rules.discharge_required
            ? "La décharge signée est obligatoire pour cette destination."
            : "Décharge facultative pour cette destination, mais vivement conseillée.";
    }

    get canLeaveDischarge() {
        const flow = this.flow;
        return flow.files.length > 0 || !flow.rules.discharge_required;
    }

    async dischargeNext() {
        const flow = this.flow;
        if (!this.canLeaveDischarge) {
            this.notification.add("Joignez le scan ou la photo de la décharge signée.", { type: "warning" });
            return;
        }
        if (this.needsControl) {
            flow.step = 3;
            if (!flow.check) {
                await this.runCheck();
            }
            return;
        }
        // Sans contrôle par l'IA : l'identité se saisit à la main.
        flow.step = 4;
        setTimeout(() => this.nameRef.el && this.nameRef.el.focus(), 0);
    }

    // Étape 3 : lecture et contrôle ---------------------------------------------
    async runCheck() {
        const flow = this.flow;
        flow.checking = true;
        flow.elapsed = 0;
        flow.check = null;
        clearInterval(this._tick);
        const started = Date.now();
        this._tick = setInterval(() => {
            flow.elapsed = Math.round((Date.now() - started) / 1000);
        }, 1000);
        try {
            flow.check = await this.call("desk_check", [
                flow.chosenIds,
                flow.files.map((f) => ({ name: f.name, mimetype: f.mimetype, data: f.data })),
            ]);
            // Le cachet et l'identité lus sur la décharge préremplissent
            // « Qui le reçoit ».
            this.applyIdentity(flow.check.identity_read);
            this.applyStamp(flow.check.stamp_read);
        } catch {
            flow.step = 2;
        } finally {
            clearInterval(this._tick);
            flow.checking = false;
        }
    }

    async toggleAfterCheck(id) {
        const flow = this.flow;
        const index = flow.chosenIds.indexOf(id);
        const next = index >= 0 ? flow.chosenIds.filter((i) => i !== id) : [...flow.chosenIds, id];
        if (!next.length) {
            return;
        }
        const known = new Set((flow.check.rows || []).map((r) => r.delivery_id));
        if (!next.every((i) => known.has(i))) {
            // Chèque que la photo n'a pas été lue pour : nouveau contrôle.
            flow.chosenIds = next;
            await this.loadRules();
            if (flow.step >= 3) {
                flow.step = 3;
                await this.runCheck();
            } else {
                this.invalidateCheck();
            }
            return;
        }
        flow.chosenIds = next;
        await this.loadRules();
        flow.check = await this.call("desk_check_decision",
            [flow.check.id, flow.chosenIds, this.idForDecision, this.stampForDecision]);
        this.applyStamp(flow.check.stamp_read);
    }

    async addSuggested(id) {
        const flow = this.flow;
        const item = flow.check.suggested.find((s) => s.id === id);
        if (item && !flow.siblings.some((s) => s.id === id) && flow.delivery.id !== id) {
            flow.siblings.push(item);
        }
        await this.toggleAfterCheck(id);
    }

    get decision() {
        const flow = this.flow;
        if (!flow.rules.ai_active) {
            return "skip";
        }
        return flow.check ? flow.check.decision : null;
    }

    get banner() {
        const check = this.flow.check;
        if (!check) {
            return null;
        }
        const message = check.message || "";
        switch (check.decision) {
            case "confirm": {
                if (check.decision_verdict === "unavailable") {
                    return { tone: "info", icon: "fa-cloud", title: "Contrôle momentanément indisponible", short: "Contrôle différé",
                        text: "Vous pouvez confirmer : la décharge sera contrôlée automatiquement plus tard." };
                }
                // Chèque et signature reconnus, mais ni cachet du fournisseur
                // ni pièce d'identité lisible : une justification sera exigée à
                // la confirmation, on l'annonce dès maintenant au lieu
                // d'afficher un résultat tout vert.
                const read = check.identity_read;
                const stamp = check.stamp_read || {};
                const needsId = !stamp.proves || check.id_required_with_stamp;
                if (read && !read.usable && needsId && !this.flow.recipientDone) {
                    const why = stamp.proves
                        ? "La destination exige la pièce d'identité même avec le cachet du fournisseur. "
                        : "Aucun cachet du fournisseur n'a été reconnu. ";
                    return { tone: "warn", icon: "fa-id-card-o",
                        title: stamp.proves ? "Chèque, cachet et signature reconnus, pièce d'identité non lue"
                            : "Chèque et signature reconnus, ni cachet ni pièce d'identité lisible",
                        short: stamp.proves ? "Pièce non lue" : "Ni cachet ni pièce",
                        text: why + (read.seen
                            ? "Le numéro de la pièce est illisible sur la photocopie."
                            : "La photocopie de la pièce d'identité n'apparaît pas sur la décharge.")
                            + "\nSi la décharge porte le cachet du fournisseur, vous le direz à l'étape suivante."
                            + " Sinon, remplacez-la par une photocopie complète, ou saisissez le numéro de la pièce"
                            + " présentée : une justification sera demandée." };
                }
                return { tone: "ok", icon: "fa-check-circle", title: "Décharge reconnue", short: "Décharge reconnue",
                    text: stamp.proves
                        ? "C'est la photocopie de ce chèque, avec le cachet du fournisseur et une signature."
                        : "C'est la photocopie de ce chèque, signée, avec la pièce d'identité de la personne." };
            }
            case "reason":
                return { tone: "warn", icon: "fa-exclamation-triangle",
                    title: "Le contrôle n'a pas confirmé la décharge", short: "Justification exigée", text: message };
            case "retake":
                return { tone: "warn", icon: "fa-camera", title: "Décharge à reprendre", short: "Décharge à reprendre", text: message };
            case "blocked":
                return { tone: "bad", icon: "fa-ban", title: "Décharge refusée", short: "Décharge refusée", text: message };
            default:
                return { tone: "neutral", icon: "fa-info-circle", title: "Décharge jointe sans contrôle", short: "Sans contrôle",
                    text: "Le contrôle par l'IA n'est pas actif pour cette destination." };
        }
    }

    get chosenRows() {
        const check = this.flow.check;
        return check ? check.rows.filter((r) => r.chosen) : [];
    }

    criterionIcon(result) {
        return {
            match: "fa-check-circle sec-desk__ok",
            near: "fa-question-circle sec-desk__warn",
            mismatch: "fa-times-circle sec-desk__bad",
            unread: "fa-eye-slash sec-desk__muted",
        }[result] || "fa-eye-slash sec-desk__muted";
    }

    get signature() {
        const check = this.flow.check;
        const state = (check && check.signature_state) || "none";
        const info = SIGNATURE[state] || SIGNATURE.none;
        const icon = { ok: "fa-check-circle sec-desk__ok", warn: "fa-question-circle sec-desk__warn",
            bad: "fa-times-circle sec-desk__bad" }[info.tone];
        return { ...info, icon, mention: (check && check.receipt_mention_read) || "" };
    }

    /** Ce que l'IA a lu de la pièce d'identité (étape 3). */
    get identityRead() {
        const check = this.flow.check;
        const read = (check && check.identity_read) || {};
        const seen = Boolean(read.seen);
        let tone = "ok";
        let text = "Lue : elle préremplit l'étape suivante";
        if (!seen && read.usable) {
            tone = "warn";
            text = "Pas de photocopie de la pièce : numéro écrit à la main";
        } else if (!seen && check && check.stamp_read && check.stamp_read.proves && !check.id_required_with_stamp) {
            tone = "ok";
            text = "Pas de photocopie de pièce : inutile, le cachet suffit";
        } else if (!seen) {
            tone = "bad";
            text = "Photocopie de la pièce absente";
        } else if (!read.usable) {
            tone = "warn";
            text = "Numéro illisible sur la photocopie";
        } else if (read.expired) {
            tone = "warn";
            text = "Lue — pièce expirée";
        } else if (read.legibility === "poor") {
            tone = "warn";
            text = "Lue, mais peu lisible : à relire";
        }
        const details = [];
        if (read.name) {
            details.push(read.name);
        }
        if (read.expiry) {
            details.push(`valable jusqu'au ${read.expiry}`);
        }
        return {
            number: read.number_display || "",
            icon: { ok: "fa-check-circle sec-desk__ok", warn: "fa-question-circle sec-desk__warn",
                bad: "fa-times-circle sec-desk__bad" }[tone],
            text,
            details: details.join(" · "),
        };
    }

    get nameHint() {
        const check = this.flow.check;
        if (!this.controlled) {
            return "";
        }
        const typed = (this.flow.recipient.name || "").trim();
        const onId = ((check && check.id_document_name) || "").trim();
        const read = onId || ((check && check.recipient_name_read) || "").trim();
        if (!read || !typed) {
            return "";
        }
        const norm = (s) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toUpperCase()
            .replace(/[^A-Z ]/g, " ").split(/\s+/).filter((w) => w.length > 1);
        const a = new Set(norm(typed));
        const common = norm(read).filter((w) => a.has(w));
        if (common.length) {
            return "";
        }
        const where = onId ? "Nom sur la pièce d'identité" : "Nom écrit sur la décharge";
        return `${where} : « ${read} ». Vérifiez qu'il s'agit bien de la personne présente.`;
    }

    get reasonLength() {
        return (this.flow.reason || "").trim().length;
    }

    get readyForConfirm() {
        const flow = this.flow;
        if (!flow.delivery || this.recipientErrors.length || !this.canLeaveDischarge) {
            return false;
        }
        if (!this.needsControl) {
            return true;
        }
        if (!flow.check) {
            return false;
        }
        const decision = this.decision;
        if (decision === "confirm" || decision === "skip") {
            return true;
        }
        return decision === "reason" && this.reasonLength >= this.limits.reason_min;
    }

    retake() {
        this.releaseFiles(this.flow.files);
        this.flow.files = [];
        this.invalidateCheck();
        this.flow.step = 2;
    }

    controlNext() {
        if (!this.canLeaveControl) {
            return;
        }
        this.flow.step = 4;
        setTimeout(() => this.nameRef.el && this.nameRef.el.focus(), 0);
    }

    // Étape 5 : confirmation --------------------------------------------------
    get summaryControl() {
        const flow = this.flow;
        if (!flow.files.length) {
            return { tone: "warn", text: "Remise sans décharge" };
        }
        if (!flow.rules.ai_active) {
            return { tone: "neutral", text: "Décharge jointe, sans contrôle par l'IA" };
        }
        const banner = this.banner;
        return banner ? { tone: banner.tone, text: banner.title } : { tone: "neutral", text: "—" };
    }

    async confirm() {
        const flow = this.flow;
        if (this.decision === "reason" && this.reasonLength < this.limits.reason_min) {
            this.notification.add(
                `Expliquez en une phrase (${this.limits.reason_min} caractères au moins) pourquoi vous confirmez.`,
                { type: "warning" });
            this.reasonRef.el && this.reasonRef.el.focus();
            return;
        }
        if (!this.readyForConfirm || !flow.acknowledged || this.state.busy) {
            return;
        }
        const r = flow.recipient;
        const values = {
            delivery_ids: flow.chosenIds,
            delivered_date: r.date,
            recipient_name: r.name.trim(),
            recipient_id_number: this.idNumberValue,
            recipient_id_kind: r.idType,
            supplier_stamp: Boolean(r.stamp),
            courier_id: this.chosenCourier ? this.chosenCourier.id : false,
            recipient_phone: (r.phone || "").trim(),
            note: (flow.note || "").trim(),
        };
        if (this.controlled) {
            values.check_id = flow.check.id;
            values.reason = flow.check.decision === "reason" ? flow.reason.trim() : "";
        } else {
            values.files = flow.files.map((f) => ({ name: f.name, mimetype: f.mimetype, data: f.data }));
        }
        this.state.busy = true;
        try {
            flow.done = await this.call("desk_confirm", [values]);
            this.releaseFiles(flow.files);
            flow.files = flow.files.map((f) => ({ ...f, url: "", data: "" }));
            await this.loadOverview();
        } finally {
            this.state.busy = false;
        }
    }

    get doneTone() {
        const state = this.flow.done && this.flow.done.state;
        return state === "review" ? "warn" : state === "pending" ? "info" : "ok";
    }

    // ------------------------------------------------------------------
    // Petites actions du gabarit
    // ------------------------------------------------------------------
    stop() {}

    clearSelection() {
        this.state.selected = [];
    }

    acknowledgeSelected() {
        return this.acknowledge([...this.state.selected]);
    }

    closePreview() {
        this.state.preview = null;
    }

    toggleZoom() {
        if (this.state.preview) {
            this.state.preview.zoom = !this.state.preview.zoom;
        }
    }

    onDropKeydown(ev) {
        if (ev.key === "Enter" || ev.key === " ") {
            ev.preventDefault();
            this.pickFiles();
        }
    }

    get dateDisplay() {
        const value = this.flow.recipient.date;
        if (!value) {
            return "—";
        }
        const [y, m, d] = value.split("-");
        return `${d}/${m}/${y}`;
    }

    // ------------------------------------------------------------------
    // Navigation vers Odoo
    // ------------------------------------------------------------------
    openForm(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: DELIVERY,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openDashboard() {
        this.action.doAction("ivorycocoa_secretariat.action_secretariat_cheque_dashboard");
    }
}

class ConfirmRestartDialog extends Component {
    static template = "ivorycocoa_secretariat.ChequeDeskRestartDialog";
    static components = { Dialog };
    static props = ["confirm", "close"];

    async onConfirm() {
        await this.props.confirm();
        this.props.close();
    }
}

registry.category("actions").add("secretariat_cheque_desk", SecretariatChequeDesk);
