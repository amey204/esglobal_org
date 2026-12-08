# -*- coding: utf-8 -*-
"""Move menu lines onto the course and dish masters.

Each existing line gets the course record for its old course key, and a dish
master is created per company for every distinct dish name already on menus,
so the masters start from what the kitchen actually serves.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    if not version:
        return
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    courses = {course.code: course for course in env['esg.catering.course'].search([('code', '!=', False)])}
    Dish = env['esg.catering.dish'].with_context(active_test=False)
    lines = env['esg.catering.menu.line'].search([])
    dishes = {}
    for line in lines:
        course = courses.get(line.course)
        company = (line.lead_id or line.order_id or line.menu_id).company_id
        key = (company.id, (line.dish or '').strip().lower())
        if key[1] and key not in dishes:
            dish = Dish.search([('company_id', '=', company.id), ('name', '=ilike', line.dish.strip())], limit=1)
            dishes[key] = dish or Dish.create({
                'name': line.dish.strip(), 'course_id': course.id if course else False,
                'cuisine': line.cuisine, 'is_veg': line.is_veg, 'portion': line.portion,
                'calories': line.calories, 'allergens': line.allergens, 'diet': line.diet,
                'company_id': company.id or False,
            })
        values = {}
        if course and not line.course_id:
            values['course_id'] = course.id
        if key[1] and not line.dish_id:
            values['dish_id'] = dishes[key].id
        if values:
            line.write(values)
    _logger.info('Menu lines moved to masters: %s lines, %s dishes.', len(lines), len(dishes))
