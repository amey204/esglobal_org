"""Where a converted opportunity lands, and what it takes to undo that.

Converting a lead left it standing in the first stage of the pipeline, still
labelled "Lead", so the status bar disagreed with the record: the buttons said
opportunity and the stage said lead. Going the other way had the opposite
problem -- anyone could turn an opportunity back into a lead silently, losing
its place in the pipeline and its reporting with no trace of who decided that.
"""

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# The pipeline used to move only by hand, so a deal sat at Opportunity while
# its quotation was already signed, and every report read the stage, not the
# work. Each event is something the system already records.
ESG_STAGE_EVENTS = [
    ('enquiry', 'Enquiry registered'),
    ('requirements', 'Requirement sheet completed'),
    ('proposal', 'Venue checked and menu proposed'),
    ('sampling', 'Food sampling completed'),
    ('costing', 'Menu and costing prepared'),
    ('quotation', 'First quotation created'),
    ('negotiation', 'Quotation sent to the client'),
    ('won', 'Client accepted the quotation'),
    ('kyc', 'Waiting on KYC and credit'),
    ('advance', 'Order confirmed, advance awaited'),
    ('order', 'Order confirmed'),
]


class CrmStage(models.Model):
    _inherit = 'crm.stage'

    esg_opportunity_entry = fields.Boolean(
        string='Opportunity Entry Stage',
        help='The stage a lead lands in the moment it is converted. Tick it on '
             'one stage per pipeline. Where none is ticked, the earliest stage '
             'whose name mentions "opportunity" is used, so an unconfigured '
             'pipeline still behaves sensibly.')
    esg_stage_event = fields.Selection(
        ESG_STAGE_EVENTS, string='Moves Here When',
        help='The deal moves into this stage on its own when this happens. '
             'Moves only go forward: a deal already further along stays where '
             'it is, and the stage can still be changed by hand. Tag one stage '
             'per event in each pipeline; leave it empty for stages that are '
             'only ever set by hand.')
    esg_probability = fields.Float(
        string='Probability (%)',
        help='Automatic probability for a deal in this stage while predictive '
             'scoring has no won or lost history to learn from. Once it has, its '
             'own prediction is used. A probability typed on the deal is kept.')
    esg_service_type_ids = fields.Many2many(
        'esg.crm.service.type', 'esg_crm_stage_service_type_rel', 'stage_id', 'type_id',
        string='Only for Service Types',
        help='Leave empty for a stage every deal in the pipeline goes through. '
             'Set it for a step only some services have -- Event brief for '
             'Event Catering, Site visit for Industrial Catering -- and deals '
             'of other service types never see or enter it.')
    esg_stage_enforce = fields.Boolean(
        string='Check Before Entering',
        help='A deal moved here by hand must already have what this stage '
             'stands for -- the check completed, the quotation sent, the '
             'order confirmed. Moving back is not restricted. Set per stage, '
             'so each pipeline decides for itself.')


class CrmLeadStageFlow(models.Model):
    _inherit = 'crm.lead'

    # The pipeline is one list of stages for both phases, so a lead could be
    # dropped straight into Enquiry or Negotiation from the Stage column, and an
    # opportunity pulled back to Lead or Qualification, without ever converting
    # or reversing. The Opportunity entry stage is the line between them: a lead
    # sees the stages before it, an opportunity sees it and everything after.
    esg_allowed_stage_ids = fields.Many2many(
        'crm.stage', compute='_compute_esg_allowed_stage_ids',
        string='Stages for this phase')

    @api.depends('type', 'team_id', 'esg_service_type_id')
    def _compute_esg_allowed_stage_ids(self):
        Stage = self.env['crm.stage']
        cache = {}
        for lead in self:
            key = (lead.team_id.id, lead.type, lead.esg_service_type_id.id)
            if key not in cache:
                stages = Stage.search(lead._esg_stage_domain(), order='sequence, id')
                entry = lead._esg_opportunity_entry_stage()
                if entry:
                    line = (entry.sequence, entry.id)
                    if lead.type == 'opportunity':
                        stages = stages.filtered(lambda s: (s.sequence, s.id) >= line)
                    else:
                        stages = stages.filtered(lambda s: (s.sequence, s.id) < line)
                cache[key] = stages
            lead.esg_allowed_stage_ids = cache[key]

    @api.model
    def _read_group_stage_ids(self, stages, domain):
        """Pipeline columns for the company being worked in, not every company.

        Stages belong to sales teams, and teams to companies. Odoo adds the
        columns of the user's own team, so a user whose team sits in another
        group company saw that company's whole process -- Changes requested,
        Client review, Agreement upload -- beside the catering stages. The
        columns now come from the active company's teams, and the opportunity
        pipeline leaves out the lead-phase stages (before the Opportunity entry
        stage). A column that holds records is always shown.
        """
        Team = self.env['crm.team'].sudo()
        company = self.env.company
        teams = Team.browse(self.env.context.get('default_team_id') or []).exists()
        if self.env.context.get('show_user_team_stages'):
            teams |= self.env.user.sudo().crm_team_ids
        teams = teams.filtered(lambda team: team.company_id == company)
        if not teams:
            teams = Team.search([('company_id', '=', company.id)])
        if not teams:
            return super()._read_group_stage_ids(stages, domain)
        Stage = self.env['crm.stage'].sudo()
        columns = Stage.search(['|', ('id', 'in', stages.ids), ('team_ids', 'in', teams.ids)])
        if self.env.context.get('default_type') == 'opportunity':
            lead_phase = Stage
            for team in teams:
                entry = Stage.search([('team_ids', 'in', team.ids), ('esg_opportunity_entry', '=', True)],
                                     order='sequence, id', limit=1)
                if entry:
                    lead_phase |= Stage.search([
                        ('team_ids', 'in', team.ids), ('esg_opportunity_entry', '=', False),
                        '|', ('sequence', '<', entry.sequence),
                        '&', ('sequence', '=', entry.sequence), ('id', '<', entry.id)])
            columns -= lead_phase - stages
        return stages.browse(columns.sorted(lambda stage: (stage.sequence, stage.id)).ids)

    def _esg_stage_domain(self):
        """Stages this record's pipeline can actually show."""
        self.ensure_one()
        if self.team_id:
            domain = ['|', ('team_ids', '=', False), ('team_ids', 'in', self.team_id.ids)]
        else:
            domain = [('team_ids', '=', False)]
        if self.esg_service_type_id:
            return domain + ['|', ('esg_service_type_ids', '=', False),
                             ('esg_service_type_ids', 'in', self.esg_service_type_id.ids)]
        return domain + [('esg_service_type_ids', '=', False)]

    def _esg_opportunity_entry_stage(self):
        """The stage a freshly converted opportunity belongs in."""
        self.ensure_one()
        Stage = self.env['crm.stage']
        base = self._esg_stage_domain()
        stage = Stage.search(
            base + [('esg_opportunity_entry', '=', True)], order='sequence, id', limit=1)
        if not stage:
            stage = Stage.search(
                base + [('name', 'ilike', 'opportunity')], order='sequence, id', limit=1)
        return stage

    _ESG_STAGE_NEEDS = {
        'enquiry': 'Register the enquiry first.',
        'requirements': 'Complete the site visit check: the requirement sheet has to be recorded and signed.',
        'proposal': 'Complete the venue check and menu proposal check.',
        'sampling': 'Complete the food sampling check: dishes sampled, feedback recorded, signed sheet attached.',
        'costing': 'Complete the menu cycle and costing check.',
        'quotation': 'Create the quotation. All pre-quote checks have to be complete for that.',
        'negotiation': 'Send the quotation to the client.',
        'won': 'The client has to accept the quotation first.',
        'kyc': 'The client has to accept the quotation first.',
        'advance': 'Confirm the order; this stage is for orders that require an advance.',
        'order': 'Confirm the order.',
    }

    def _esg_stage_event_met(self, event):
        """Whether what a stage stands for has actually been recorded."""
        self.ensure_one()
        orders = self.order_ids.filtered(lambda order: order.state != 'cancel') \
            if 'order_ids' in self._fields else self.env['sale.order']
        if event == 'enquiry':
            return bool(self.esg_enquiry_number)
        if event in ('requirements', 'proposal', 'sampling', 'costing'):
            checks = self.esg_prequote_check_ids.filtered(
                lambda check: check.active and check.stage_event == event)
            return bool(checks) and all(check.state == 'done' for check in checks)
        if event == 'quotation':
            return bool(orders)
        if event == 'negotiation':
            return bool(orders.filtered(lambda order: order.state in ('sent', 'sale')))
        if event in ('won', 'kyc'):
            return bool(orders.filtered(lambda order: order.signature or order.state == 'sale'))
        if event == 'advance':
            return bool(orders.filtered(
                lambda order: order.state == 'sale' and order.esg_advance_required))
        if event == 'order':
            return bool(orders.filtered(lambda order: order.state == 'sale'))
        return True

    def _esg_assert_stage_entry(self, stage):
        """Refuse a hand move forward into a stage whose work is not recorded."""
        if stage.esg_service_type_ids:
            for lead in self.filtered('esg_service_type_id'):
                if lead.esg_service_type_id not in stage.esg_service_type_ids:
                    raise UserError(_(
                        '%(stage)s is only for %(types)s; "%(deal)s" is %(type)s.',
                        stage=stage.name, deal=lead.name,
                        types=', '.join(stage.esg_service_type_ids.mapped('name')),
                        type=lead.esg_service_type_id.name))
        if not (stage.esg_stage_enforce and stage.esg_stage_event):
            return
        for lead in self.filtered(lambda record: record.type == 'opportunity'):
            current = lead.stage_id
            if current and (current.sequence, current.id) >= (stage.sequence, stage.id):
                continue
            if not lead._esg_stage_event_met(stage.esg_stage_event):
                raise UserError(_(
                    '"%(deal)s" cannot move to %(stage)s yet. %(needs)s',
                    deal=lead.name, stage=stage.name,
                    needs=self._ESG_STAGE_NEEDS.get(stage.esg_stage_event, '')))

    def _esg_stage_for_event(self, event):
        """The stage this pipeline tags for an event, if it tags one."""
        self.ensure_one()
        return self.env['crm.stage'].sudo().search(
            self._esg_stage_domain() + [('esg_stage_event', '=', event)],
            order='sequence, id', limit=1)

    def _esg_advance_stage(self, event, not_before=None):
        """Move each open opportunity forward to the stage tagged for event.

        Forward only: a deal already at or past that stage stays put, so an
        event that fires late -- a second quotation, a resent one -- never
        drags it back. not_before names an event whose stage the deal must
        already have reached, so a KYC request raised early does not jump a
        fresh opportunity past its enquiry and quotation.
        """
        for lead in self.sudo():
            if lead.type != 'opportunity' or not lead.active:
                continue
            stage = lead._esg_stage_for_event(event)
            if not stage or stage == lead.stage_id:
                continue
            current = lead.stage_id
            if current and (current.sequence, current.id) >= (stage.sequence, stage.id):
                continue
            if not_before:
                floor = lead._esg_stage_for_event(not_before)
                if floor and (not current
                              or (current.sequence, current.id) < (floor.sequence, floor.id)):
                    continue
            lead.with_context(esg_stage_auto=True).stage_id = stage

    def _pls_get_naive_bayes_probabilities(self, batch_mode=False, is_tooltip=False):
        """Standard predictive scoring first; the stage's own figure when it has none.

        Odoo's scoring skips every deal of a team that has never won and lost
        a deal, and leaves its probability at zero however far the deal
        moves. Those deals take the probability set on their stage instead,
        so moving the deal moves the figure. Once the team has history, the
        prediction -- which already weighs the stage -- takes over. Every
        caller unpacks a pair, but Odoo's early exits return the bare dict,
        so the result is always handed back as a pair.
        """
        result = super()._pls_get_naive_bayes_probabilities(
            batch_mode=batch_mode, is_tooltip=is_tooltip)
        pair = isinstance(result, tuple)
        probabilities = result[0] if pair else result
        for lead in self:
            if lead.id in probabilities or not lead.stage_id:
                continue
            if batch_mode and (not lead.active or lead.won_status != 'pending'):
                continue
            fallback = lead.stage_id.esg_probability
            if fallback:
                probabilities[lead.id] = min(max(fallback, 0.0), 100.0)
        tooltip = result[1] if pair else {}
        if is_tooltip and tooltip and len(self) == 1 and self.id in probabilities \
                and not tooltip.get('probability'):
            tooltip['probability'] = probabilities[self.id]
        return probabilities, tooltip

    def _esg_assert_revert_approved(self):
        """Refuse to turn an opportunity back into a lead without an approval.

        A conversion is not just a flag: the record changes pipeline, reporting
        and ownership, and anything already quoted against it stops making
        sense. Reversing one is a decision somebody should be answerable for,
        so it goes through the same approval module as the rest of the matrix.
        """
        for lead in self:
            company = lead.company_id or self.env.company
            if not company.esg_revert_approval_required:
                continue
            state = (lead.dyn_approval_state
                     if 'dyn_approval_state' in lead._fields else False)
            if state == 'approved':
                continue
            raise UserError(_(
                'Turning the opportunity "%(name)s" back into a lead needs an '
                'approval first, and this one is %(state)s.\n\n'
                'Submit it for approval and convert it once the approval is '
                'granted. If no approval route exists for CRM leads yet, add one '
                'under CRM / Configuration / Approvals, limits & KYC, or turn off '
                '"Approval to Reverse a Conversion" for %(company)s if this company '
                'does not want the control.',
                name=lead.display_name,
                state=dict(lead._fields['dyn_approval_state'].selection).get(
                    state, _('not submitted')) if state else _('not submitted'),
                company=company.display_name,
            ))

    def _esg_leave_lead_phase(self):
        """Put opportunities standing in a lead stage on the Opportunity entry stage.

        An opportunity created straight from the pipeline took the first stage
        of its team -- Lead -- so the pipeline showed lead columns full of
        opportunities. An opportunity never belongs before the entry stage.
        """
        for lead in self.filtered(lambda record: record.type == 'opportunity'):
            entry = lead._esg_opportunity_entry_stage()
            current = lead.stage_id
            if entry and (not current or (current.sequence, current.id) < (entry.sequence, entry.id)):
                lead.with_context(esg_stage_auto=True).stage_id = entry

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        leads._esg_leave_lead_phase()
        return leads

    def write(self, vals):
        if vals.get('stage_id') and not self.env.context.get('esg_stage_auto'):
            self._esg_assert_stage_entry(self.env['crm.stage'].browse(vals['stage_id']))
        if vals.get('type') == 'lead':
            self.filtered(
                lambda lead: lead.type == 'opportunity')._esg_assert_revert_approved()
        converting = (self.filtered(lambda lead: lead.type != 'opportunity')
                      if vals.get('type') == 'opportunity' else self.browse())
        res = super().write(vals)
        # After the conversion, not before: the team may be set by the same
        # write, and which stages exist depends on the team.
        for lead in converting:
            stage = lead._esg_opportunity_entry_stage()
            if stage and lead.stage_id != stage:
                lead.with_context(esg_stage_auto=True).stage_id = stage
        return res

