from markupsafe import Markup
from odoo import Command, fields, models


class StockLocation(models.Model):
    _inherit = "stock.location"

    is_construction_material = fields.Boolean(
        "Construction Materials Location",
        copy=False,
        help="Location of the materials bought for a construction project.",
    )
    is_construction_root = fields.Boolean(
        "Construction Projects Root",
        copy=False,
        help="Parent location of the company's construction project locations.",
    )


class StockQuant(models.Model):
    _inherit = "stock.quant"

    def action_construction_history(self):
        """Where this material came from to this location and where it went."""
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "stock.stock_move_line_action"
        )
        action["domain"] = [
            ("product_id", "=", self.product_id.id),
            ("state", "=", "done"),
            "|",
            ("location_id", "=", self.location_id.id),
            ("location_dest_id", "=", self.location_id.id),
        ]
        action["context"] = {"create": False}
        action["name"] = self.env._("%s: moves", self.product_id.display_name)
        return action


class StockMove(models.Model):
    _inherit = "stock.move"

    def _action_done(self, cancel_backorder=False):
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        moves.filtered(
            lambda m: (
                m.state == "done"
                and m.purchase_line_id.construction_package_id
                and m.location_dest_id.is_construction_material
            )
        )._construction_feed_package()
        return moves

    def _construction_feed_package(self):
        """Goods bought for a work package are added to that package's components (MO raw moves)
        when received: they are consumed when the package is finished and do not stay in stock."""
        productions = self.env["mrp.production"]
        for move in self:
            production = move.purchase_line_id.construction_package_id.sudo()
            if production.state in ("done", "cancel"):
                production.message_post(
                    body=Markup(
                        self.env._(
                            "<b>%(product)s</b> was received (%(qty)s %(uom)s), but the work package is already "
                            "closed: the material stays in the project location."
                        )
                    )
                    % {
                        "product": move.product_id.display_name,
                        "qty": move.quantity,
                        "uom": move.product_uom.name,
                    }
                )
                continue
            vals = production._get_move_raw_values(
                move.product_id, move.quantity, move.product_uom
            )
            vals["location_id"] = move.location_dest_id.id
            production.write({"move_raw_ids": [Command.create(vals)]})
            production.message_post(
                body=Markup(
                    self.env._(
                        "Component added from a purchase: <b>%(product)s</b> - %(qty)s %(uom)s (%(ref)s)."
                    )
                )
                % {
                    "product": move.product_id.display_name,
                    "qty": move.quantity,
                    "uom": move.product_uom.name,
                    "ref": move.reference or move.origin or "",
                }
            )
            productions |= production
        productions.filtered(
            lambda p: p.state in ("confirmed", "progress")
        ).action_assign()
