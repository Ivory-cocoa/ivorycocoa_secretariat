/** @odoo-module **/

/**
 * Tableau de bord « Remise des chèques » de la secrétaire.
 *
 * Tout vient de `secretariat.cheque.dashboard.get_dashboard_data`, lu avec
 * les droits de l'utilisatrice : une secrétaire ne voit que les chèques de
 * ses destinations. Chaque action ouvre l'écran ou l'assistant Odoo habituel
 * et recharge le tableau à son retour.
 */

import { Component, useState, onWillStart } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const DELIVERY = "secretariat.cheque.delivery";

const EMPTY = {
    user: { name: "", is_manager: false, has_destination: true },
    destinations: [],
    alert_only: [],
    unstaffed: [],
    selected_destination_id: false,
    per_destination: [],
    kpi: {
        pending_count: 0, pending_amount: "", alert_count: 0, critical_count: 0,
        not_received_count: 0, delivered_month_count: 0, delivered_month_amount: "",
        average_delay: null, without_discharge_count: 0, anomaly_count: 0,
    },
    overdue: [],
    pending: [],
    by_beneficiary: [],
    recent: [],
    today: "",
};

export class SecretariatChequeDashboard extends Component {
    static template = "ivorycocoa_secretariat.ChequeDashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            destinationId: false,
            data: JSON.parse(JSON.stringify(EMPTY)),
        });
        onWillStart(() => this.loadData());
    }

    async loadData() {
        this.state.loading = true;
        try {
            const result = await this.orm.call(
                "secretariat.cheque.dashboard", "get_dashboard_data",
                [this.state.destinationId || false]);
            this.state.data = Object.assign(JSON.parse(JSON.stringify(EMPTY)), result || {});
            this.state.destinationId = this.state.data.selected_destination_id || false;
        } catch (error) {
            this.notification.add(
                "Le tableau de bord des chèques n'a pas pu être chargé.", { type: "danger" });
            console.error("Remise des chèques :", error);
        } finally {
            this.state.loading = false;
        }
    }

    // ------------------------------------------------------------------
    // Affichage
    // ------------------------------------------------------------------
    get priorityRows() {
        const data = this.state.data;
        return data.overdue.length ? data.overdue : data.pending;
    }

    get priorityTitle() {
        return this.state.data.overdue.length
            ? "En retard — à remettre en priorité"
            : "Prochains chèques à remettre";
    }

    levelLabel(level) {
        return { ok: "Dans les délais", alert: "En retard", critical: "Critique" }[level] || "";
    }

    // ------------------------------------------------------------------
    // Navigation
    // ------------------------------------------------------------------
    onDestinationChange(ev) {
        this.state.destinationId = parseInt(ev.target.value) || false;
        this.loadData();
    }

    _scopeDomain() {
        return this.state.destinationId
            ? [["destination_id", "=", this.state.destinationId]]
            : [];
    }

    openList(name, domain, context = {}) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name,
            res_model: DELIVERY,
            views: [[false, "list"], [false, "form"], [false, "pivot"]],
            domain: [...this._scopeDomain(), ...domain],
            context,
            target: "current",
        }, { onClose: () => this.loadData() });
    }

    openPending() {
        this.openList("Chèques à remettre", [["state", "=", "to_deliver"]]);
    }
    openOverdue() {
        this.openList("Chèques en retard", [["alert_level", "in", ["alert", "critical"]]]);
    }
    openCritical() {
        this.openList("Chèques critiques", [["alert_level", "=", "critical"]]);
    }
    openNotReceived() {
        this.openList("Pas encore reçus au secrétariat",
            [["state", "=", "to_deliver"], ["received_date", "=", false]]);
    }
    openDeliveredMonth() {
        const now = new Date();
        const first = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-01`;
        this.openList("Remis ce mois-ci",
            [["state", "=", "delivered"], ["delivered_date", ">=", first]]);
    }
    openWithoutDischarge() {
        this.openList("Remis sans décharge",
            [["state", "=", "delivered"], ["has_discharge", "=", false]]);
    }
    openAnomalies() {
        this.openList("Chèques annulés après leur remise",
            [["cancelled_after_delivery", "=", true]]);
    }
    openDesk() {
        this.action.doAction("ivorycocoa_secretariat.action_secretariat_cheque_desk");
    }
    openSearch() {
        this.action.doAction("ivorycocoa_secretariat.action_secretariat_cheque_delivery",
            { onClose: () => this.loadData() });
    }
    openDischarges() {
        this.action.doAction("ivorycocoa_secretariat.action_secretariat_cheque_discharges");
    }
    openDestinations() {
        this.action.doAction("ivorycocoa_secretariat.action_secretariat_cheque_destination",
            { onClose: () => this.loadData() });
    }
    openDelivery(id) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: DELIVERY,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        }, { onClose: () => this.loadData() });
    }

    // ------------------------------------------------------------------
    // Actions sur les chèques
    // ------------------------------------------------------------------
    async _run(method, ids) {
        try {
            const action = await this.orm.call(DELIVERY, method, [ids]);
            if (action && typeof action === "object") {
                await this.action.doAction(action, { onClose: () => this.loadData() });
            }
            if (!action || action.tag === "display_notification") {
                await this.loadData();
            }
        } catch (error) {
            // L'erreur métier (UserError) est déjà affichée par Odoo.
            await this.loadData();
            throw error;
        }
    }

    confirm(ev, ids) {
        ev.stopPropagation();
        // Le guichet guide la remise ; il propose lui-même les autres chèques
        // du bénéficiaire, à cocher.
        this.action.doAction({
            type: "ir.actions.client",
            tag: "secretariat_cheque_desk",
            name: "Guichet de remise",
            params: { delivery_id: ids[0], delivery_ids: ids },
        }, { onClose: () => this.loadData() });
    }
    acknowledge(ev, ids) {
        ev.stopPropagation();
        this._run("action_acknowledge_receipt", ids);
    }
    printDischarge(ev, ids) {
        ev.stopPropagation();
        this._run("action_print_discharge_form", ids);
    }
    viewDischarge(ev, id) {
        ev.stopPropagation();
        this._run("action_view_discharge", [id]);
    }
}

registry.category("actions").add("secretariat_cheque_dashboard", SecretariatChequeDashboard);
