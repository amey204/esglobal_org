from odoo import fields, models

from .common import HOLD_TYPES


class EcsRejectionReason(models.Model):
    _name = 'ecs.rejection.reason'
    _description = 'Delivery Rejection Reason'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    quality_incident = fields.Boolean(
        string='QC Incident', help='Also logged as a quality incident for follow-up.')
    billable = fields.Boolean(
        string='Still Billable',
        help='Rejected meals stay on the bill (e.g. client-side reason). Otherwise they are credited.')
    default_action = fields.Selection(
        [('none', 'No replacement'), ('replace', 'Replace the same day'), ('back_order', 'Back-order next day')],
        string='Default Follow-up', default='none', required=True)


class EcsHygieneTemplate(models.Model):
    _name = 'ecs.hygiene.template'
    _description = 'Hygiene Checklist Item'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', help='Leave empty for every catering company.')


class EsgCateringDish(models.Model):
    _inherit = 'esg.catering.dish'

    ecs_product_id = fields.Many2one(
        'product.product', string='Production Product',
        help='The manufactured product whose bill of materials is the recipe for one '
             'portion (or one batch). Used to explode raw materials and create '
             'manufacturing orders.')
    ecs_portions_per_pan = fields.Integer(
        string='Portions per Pan', help='Standard portions per pan, e.g. 18 for chicken curry.')
    ecs_pan_size = fields.Char(string='Pan Size', help='E.g. 4-inch, 8-inch.')
    ecs_hold_type = fields.Selection(HOLD_TYPES, string='Holding', default='hot')
