# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestStagePhase(TransactionCase):
    """A lead picks from lead stages, an opportunity from opportunity stages."""

    def setUp(self):
        super().setUp()
        self.team = self.env['crm.team'].create({'name': 'Phase test team'})
        Stage = self.env['crm.stage']
        mk = lambda name, seq, entry=False: Stage.create({
            'name': name, 'sequence': seq, 'team_ids': [(6, 0, self.team.ids)],
            'esg_opportunity_entry': entry})
        self.s_lead = mk('Phase Lead', 9001)
        self.s_qual = mk('Phase Qualified', 9002)
        self.s_opp = mk('Phase Opportunity', 9003, entry=True)
        self.s_quote = mk('Phase Quotation', 9004)

    def _ours(self, record):
        return record.esg_allowed_stage_ids & (
            self.s_lead | self.s_qual | self.s_opp | self.s_quote)

    def test_lead_sees_only_stages_before_opportunity(self):
        lead = self.env['crm.lead'].create({
            'name': 'Phase lead', 'type': 'lead', 'team_id': self.team.id})
        self.assertEqual(self._ours(lead), self.s_lead | self.s_qual)

    def test_opportunity_sees_entry_stage_and_after(self):
        opp = self.env['crm.lead'].create({
            'name': 'Phase opp', 'type': 'opportunity', 'team_id': self.team.id})
        self.assertEqual(self._ours(opp), self.s_opp | self.s_quote)


@tagged('post_install', '-at_install')
class TestStageAutomation(TransactionCase):
    """The deal moves forward on the work, and never back."""

    def setUp(self):
        super().setUp()
        # Quotations here stand in for "a quotation exists"; readiness to
        # quote is tested in test_enquiry_prequote.
        guard = patch.object(type(self.env['crm.lead']), '_esg_assert_prequote_ready',
                             lambda leads: None)
        guard.start()
        self.addCleanup(guard.stop)
        self.team = self.env['crm.team'].create({'name': 'Automation test team'})
        Stage = self.env['crm.stage']
        mk = lambda name, seq, event=False, entry=False: Stage.create({
            'name': name, 'sequence': seq, 'team_ids': [(6, 0, self.team.ids)],
            'esg_stage_event': event, 'esg_opportunity_entry': entry})
        self.s_opp = mk('Auto Opportunity', 9101, entry=True)
        self.s_enq = mk('Auto Enquiry', 9102, 'enquiry')
        self.s_quote = mk('Auto Quotation', 9103, 'quotation')
        self.s_won = mk('Auto Won', 9104, 'won')
        self.s_kyc = mk('Auto KYC', 9105, 'kyc')
        self.partner = self.env['res.partner'].create({'name': 'Automation client'})
        self.opp = self.env['crm.lead'].create({
            'name': 'Automation deal', 'type': 'opportunity', 'team_id': self.team.id,
            'partner_id': self.partner.id, 'stage_id': self.s_opp.id})

    def test_moves_forward_to_the_tagged_stage(self):
        self.opp._esg_advance_stage('enquiry')
        self.assertEqual(self.opp.stage_id, self.s_enq)

    def test_never_moves_back(self):
        self.opp.stage_id = self.s_won
        self.opp._esg_advance_stage('quotation')
        self.assertEqual(self.opp.stage_id, self.s_won)

    def test_early_kyc_request_does_not_jump_the_deal(self):
        self.opp._esg_advance_stage('kyc', not_before='won')
        self.assertEqual(self.opp.stage_id, self.s_opp)
        self.opp.stage_id = self.s_won
        self.opp._esg_advance_stage('kyc', not_before='won')
        self.assertEqual(self.opp.stage_id, self.s_kyc)

    def test_a_lead_is_not_moved(self):
        lead = self.env['crm.lead'].create({
            'name': 'Still a lead', 'type': 'lead', 'team_id': self.team.id})
        stage = lead.stage_id
        lead._esg_advance_stage('quotation')
        self.assertEqual(lead.stage_id, stage)

    def test_creating_a_quotation_moves_the_deal(self):
        self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': self.opp.id})
        self.assertEqual(self.opp.stage_id, self.s_quote)

    def test_a_hand_move_needs_what_the_stage_stands_for(self):
        """Dragging a deal to Quotation with no quotation is refused; back is free."""
        from odoo.exceptions import UserError
        self.s_quote.esg_stage_enforce = True
        with self.assertRaises(UserError):
            self.opp.stage_id = self.s_quote
        self.env['sale.order'].create({
            'partner_id': self.partner.id, 'opportunity_id': self.opp.id})
        self.assertEqual(self.opp.stage_id, self.s_quote, 'the quotation moved it there itself')
        self.opp.stage_id = self.s_enq
        self.assertEqual(self.opp.stage_id, self.s_enq, 'moving back is not restricted')

    def test_unenforced_stage_moves_freely(self):
        self.opp.stage_id = self.s_won
        self.assertEqual(self.opp.stage_id, self.s_won)


@tagged('post_install', '-at_install')
class TestStageProbability(TransactionCase):
    """Odoo's prediction when it has history, the stage's figure when it has none."""

    def setUp(self):
        super().setUp()
        # No won or lost history at all: predictive scoring cannot score.
        self.env['crm.lead.scoring.frequency'].search([]).unlink()
        self.team = self.env['crm.team'].create({'name': 'Probability test team'})
        Stage = self.env['crm.stage']
        mk = lambda name, seq, pct, entry=False: Stage.create({
            'name': name, 'sequence': seq, 'team_ids': [(6, 0, self.team.ids)],
            'esg_probability': pct, 'esg_opportunity_entry': entry})
        self.s_opp = mk('Prob Opportunity', 9301, 20, entry=True)
        self.s_quote = mk('Prob Quotation', 9302, 50)
        self.opp = self.env['crm.lead'].create({
            'name': 'Probability deal', 'type': 'opportunity',
            'team_id': self.team.id, 'stage_id': self.s_opp.id})

    def test_stage_figure_used_without_history(self):
        self.assertEqual(self.opp.probability, 20)
        self.opp.stage_id = self.s_quote
        self.assertEqual(self.opp.automated_probability, 50)
        self.assertEqual(self.opp.probability, 50)

    def test_typed_probability_is_kept(self):
        self.opp.probability = 33
        self.opp.stage_id = self.s_quote
        self.assertEqual(self.opp.probability, 33)
        self.opp.action_set_automated_probability()
        self.assertEqual(self.opp.probability, 50)

    def test_scoring_methods_still_return_a_pair(self):
        probs, tooltip = self.opp._pls_get_naive_bayes_probabilities(is_tooltip=True)
        self.assertEqual(probs[self.opp.id], 20)
        self.assertEqual(tooltip.get('probability'), 20)
        probs, _unused = self.env['crm.lead']._pls_get_naive_bayes_probabilities()
        self.assertEqual(probs, {})


@tagged('post_install', '-at_install')
class TestStageByServiceType(TransactionCase):
    """A stage set for one service type is invisible and closed to the others."""

    def setUp(self):
        super().setUp()
        Line = self.env['esg.crm.service.line']
        Type = self.env['esg.crm.service.type']
        mk_type = lambda name: Type.create({
            'name': name, 'workflow_code': 'other',
            'service_line': Line.create({'name': 'ST line ' + name}).id})
        self.t_event = mk_type('ST Event')
        self.t_ind = mk_type('ST Industrial')
        self.team = self.env['crm.team'].create({'name': 'Service type team'})
        Stage = self.env['crm.stage']
        mk = lambda name, seq, types=None, entry=False: Stage.create({
            'name': name, 'sequence': seq, 'team_ids': [(6, 0, self.team.ids)],
            'esg_opportunity_entry': entry,
            'esg_service_type_ids': [(6, 0, types.ids)] if types else False})
        self.s_opp = mk('ST Opportunity', 9401, entry=True)
        self.s_brief = mk('ST Event brief', 9402, self.t_event)
        self.s_site = mk('ST Site visit', 9403, self.t_ind)
        self.s_quote = mk('ST Quotation', 9404)

    def _opp(self, service_type):
        return self.env['crm.lead'].create({
            'name': 'ST deal', 'type': 'opportunity', 'team_id': self.team.id,
            'esg_service_line': service_type.service_line.id,
            'esg_service_type_id': service_type.id, 'stage_id': self.s_opp.id})

    def test_each_service_sees_its_own_stages(self):
        ours = self.s_opp | self.s_brief | self.s_site | self.s_quote
        event = self._opp(self.t_event)
        self.assertEqual(event.esg_allowed_stage_ids & ours, self.s_opp | self.s_brief | self.s_quote)
        industrial = self._opp(self.t_ind)
        self.assertEqual(industrial.esg_allowed_stage_ids & ours, self.s_opp | self.s_site | self.s_quote)

    def test_cannot_move_into_another_service_stage(self):
        event = self._opp(self.t_event)
        with self.assertRaises(UserError):
            event.stage_id = self.s_site
        event.stage_id = self.s_brief
        self.assertEqual(event.stage_id, self.s_brief)
