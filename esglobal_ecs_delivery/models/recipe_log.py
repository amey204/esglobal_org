"""Recipe updates leave a trail: every ingredient change on a recipe (bill of materials) is logged
on the recipe with who, when, old and new quantity."""
from markupsafe import Markup

from odoo import _, api, models


class MrpBomLineRecipeLog(models.Model):
    _inherit = 'mrp.bom.line'

    def _ecs_log(self, text_by_bom):
        for bom, lines in text_by_bom.items():
            if bom and lines:
                bom.message_post(body=Markup('<b>%s</b><ul>%s</ul>') % (
                    _('Recipe updated'), Markup('').join(Markup('<li>%s</li>') % t for t in lines)))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        log = {}
        for line in lines:
            log.setdefault(line.bom_id, []).append(_('Added %(p)s: %(q)s %(u)s', p=line.product_id.display_name,
                                                     q=line.product_qty, u=line.product_uom_id.name))
        self._ecs_log(log)
        return lines

    def write(self, vals):
        before = {line.id: (line.product_id.display_name, line.product_qty, line.product_uom_id.name)
                  for line in self} if {'product_id', 'product_qty', 'product_uom_id'} & set(vals) else {}
        res = super().write(vals)
        if before:
            log = {}
            for line in self:
                old = before[line.id]
                new = (line.product_id.display_name, line.product_qty, line.product_uom_id.name)
                if old != new:
                    log.setdefault(line.bom_id, []).append(_('%(op)s %(oq)s %(ou)s -> %(np)s %(nq)s %(nu)s',
                                                             op=old[0], oq=old[1], ou=old[2], np=new[0],
                                                             nq=new[1], nu=new[2]))
            self._ecs_log(log)
        return res

    def unlink(self):
        log = {}
        for line in self:
            log.setdefault(line.bom_id, []).append(_('Removed %(p)s (%(q)s %(u)s)', p=line.product_id.display_name,
                                                     q=line.product_qty, u=line.product_uom_id.name))
        res = super().unlink()
        self._ecs_log({bom.exists(): lines for bom, lines in log.items()})
        return res
