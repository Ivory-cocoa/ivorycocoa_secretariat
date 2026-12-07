# -*- coding: utf-8 -*-
"""Réglages du contrôle des décharges par l'IA et de l'application mobile.

Stockés en paramètres système, écrits en sudo APRÈS contrôle du groupe
Responsable du secrétariat (même principe que les autres réglages du
module). La clé d'API n'est jamais relue à l'écran : seule sa présence et
son origine s'affichent.
"""

import os

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from ..models import discharge_reader

PARAM_MIN_VERSION = 'ivorycocoa_secretariat.mobile_min_version'


class SecretariatDischargeSettingsWizard(models.TransientModel):
    _name = 'secretariat.discharge.settings.wizard'
    _description = "Contrôle des décharges et application mobile"

    api_key = fields.Char(
        string="Nouvelle clé d'API Anthropic",
        help="Laissez vide pour garder la clé actuelle.")
    clear_api_key = fields.Boolean(
        string="Supprimer la clé propre au secrétariat")
    key_source = fields.Char(string="Clé utilisée", readonly=True)
    model_name = fields.Char(
        string="Modèle", required=True, default=discharge_reader.DEFAULT_MODEL)
    effort = fields.Selection(
        [(e, e) for e in discharge_reader.EFFORTS], string="Effort",
        required=True, default=discharge_reader.DEFAULT_EFFORT,
        help="Profondeur de l'examen : « high » lit mieux les photos difficiles, "
             "« medium » répond plus vite.")
    min_app_version = fields.Char(
        string="Version minimale de l'application",
        help="Ex. 1.0.0. Une application plus ancienne demande sa mise à jour.")

    @api.model
    def _key_source(self):
        params = self.env['ir.config_parameter'].sudo()
        if (params.get_param(discharge_reader.PARAM_API_KEY) or '').strip():
            return _("Clé propre au secrétariat")
        if (params.get_param(discharge_reader.FALLBACK_API_KEY_PARAM) or '').strip():
            return _("Clé de la lecture des tickets de labo")
        if os.environ.get('ANTHROPIC_API_KEY', '').strip():
            return _("Variable d'environnement du serveur")
        return _("Aucune : le contrôle par l'IA est inactif")

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        self._check_manager()
        params = self.env['ir.config_parameter'].sudo()
        _key, model, effort = discharge_reader.get_config(self.env)
        values.update({
            'key_source': self._key_source(),
            'model_name': model,
            'effort': effort,
            'min_app_version': params.get_param(PARAM_MIN_VERSION) or '',
        })
        return values

    @api.model
    def _check_manager(self):
        if not (self.env.user.has_group('ivorycocoa_secretariat.group_secretariat_manager')
                or self.env.user.has_group('base.group_system')):
            raise AccessError(_("Réservé au Responsable du secrétariat."))

    def action_save(self):
        self.ensure_one()
        self._check_manager()
        version = (self.min_app_version or '').strip()
        if version and not all(part.isdigit() for part in version.split('.')):
            raise UserError(_("Version attendue sous la forme 1.2.0."))
        params = self.env['ir.config_parameter'].sudo()
        if self.clear_api_key:
            params.set_param(discharge_reader.PARAM_API_KEY, False)
        elif (self.api_key or '').strip():
            params.set_param(discharge_reader.PARAM_API_KEY, self.api_key.strip())
        params.set_param(discharge_reader.PARAM_MODEL, (self.model_name or '').strip())
        params.set_param(discharge_reader.PARAM_EFFORT, self.effort)
        params.set_param(PARAM_MIN_VERSION, version or False)
        return {'type': 'ir.actions.act_window_close'}
