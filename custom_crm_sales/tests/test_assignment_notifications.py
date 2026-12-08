from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLeadAssignmentNotifications(TransactionCase):
    def setUp(self):
        super().setUp()
        group = self.env.ref('sales_team.group_sale_salesman')
        self.users = self.env['res.users'].create([{
            'name': 'Assignment User %s' % i, 'login': 'assignment_test_%s' % i,
            'group_ids': [fields.Command.set([group.id])],
            'company_id': self.env.company.id,
            'company_ids': [fields.Command.set(self.env.company.ids)],
            'notification_type': 'email',
        } for i in range(2)])
        self.kind = self.env.ref('custom_crm_sales.activity_lead_assignment')

    def tasks(self, lead):
        return self.env['mail.activity'].search([('res_model', '=', 'crm.lead'),
            ('res_id', '=', lead.id), ('activity_type_id', '=', self.kind.id)])

    def test_assignment_creates_today_activity_and_inbox_without_email(self):
        count = self.env['mail.mail'].search_count([])
        lead = self.env['crm.lead'].create({'name': 'Assignment test', 'user_id': self.users[0].id})
        tasks = self.tasks(lead)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks.user_id, self.users[0])
        self.assertEqual(tasks.date_deadline, fields.Date.context_today(lead.with_user(self.users[0])))
        notifications = self.env['mail.notification'].search([
            ('mail_message_id.model', '=', 'crm.lead'), ('mail_message_id.res_id', '=', lead.id),
            ('res_partner_id', '=', self.users[0].partner_id.id), ('notification_type', '=', 'inbox')])
        self.assertTrue(notifications)
        self.assertFalse(self.env['mail.mail'].search([('mail_message_id', 'in', notifications.mail_message_id.ids)]))
        self.assertEqual(self.users[0].notification_type, 'email')
        groups = self.env['res.users'].with_user(self.users[0])._get_activity_groups()
        self.assertTrue(any(g['model'] == 'crm.lead' and g['today_count'] >= 1 for g in groups))

    def test_same_assignment_and_unrelated_edit_do_not_duplicate(self):
        lead = self.env['crm.lead'].create({'name': 'Assignment test', 'user_id': self.users[0].id})
        task = self.tasks(lead)
        lead.write({'user_id': self.users[0].id})
        lead.write({'name': 'Updated lead'})
        self.assertEqual(self.tasks(lead), task)

    def test_reassign_and_unassign_preserve_other_tasks(self):
        lead = self.env['crm.lead'].create({'name': 'Assignment test', 'user_id': self.users[0].id})
        previous = self.tasks(lead)
        other = lead.activity_schedule('mail.mail_activity_data_todo', user_id=self.users[0].id)
        lead.write({'user_id': self.users[1].id})
        self.assertEqual(self.tasks(lead).user_id, self.users[1])
        self.assertFalse(previous.active)
        self.assertTrue(other.exists())
        lead.write({'user_id': False})
        self.assertFalse(self.tasks(lead))
        self.assertTrue(other.exists())

    def test_unassigned_then_assigned(self):
        lead = self.env['crm.lead'].create({'name': 'Unassigned test', 'user_id': False})
        self.assertFalse(self.tasks(lead))
        lead.write({'user_id': self.users[0].id})
        self.assertEqual(len(self.tasks(lead)), 1)
