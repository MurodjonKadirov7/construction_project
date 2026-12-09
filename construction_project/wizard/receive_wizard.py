from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare, float_is_zero

QTY_DIGITS = 3


class ConstructionReceiveWizard(models.TransientModel):
    """Receive from inside the project: all goods and services waiting to arrive on one screen.

    Goods - the warehouse receipt is validated (when partial, the rest stays for the next receipt).
    Services - the received quantity is set on the purchase line.
    """

    _name = "construction.receive.wizard"
    _description = "Receive for a Construction Project"

    project_id = fields.Many2one(
        "construction.project", "Project", required=True, readonly=True
    )
    purchase_id = fields.Many2one(
        "purchase.order",
        "Only This Order",
        readonly=True,
        help="Empty - all confirmed orders of the project.",
    )
    line_ids = fields.One2many(
        "construction.receive.wizard.line", "wizard_id", "Waiting"
    )

    @api.model
    def _pending_lines(self, project, order=None):
        domain = [
            ("order_id.construction_project_id", "=", project.id),
            # 18: po_lock yoqilgan kompaniyada tasdiqlangan buyurtma darhol 'done' (purchase_order.py:528-532)
            ("order_id.state", "in", ("purchase", "done")),
            ("display_type", "=", False),
            ("product_id", "!=", False),
        ]
        if order:
            domain.append(("order_id", "=", order.id))
        lines = self.env["purchase.order.line"].search(
            domain, order="order_id, sequence, id"
        )
        return lines.filtered(
            lambda l: (
                float_compare(
                    l.product_qty, l.qty_received, precision_digits=QTY_DIGITS
                )
                > 0
            )
        )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        project = self.env["construction.project"].browse(
            res.get("project_id") or self.env.context.get("default_project_id")
        )
        order = self.env["purchase.order"].browse(
            res.get("purchase_id") or self.env.context.get("default_purchase_id")
        )
        if project and "line_ids" in fields_list:
            res["line_ids"] = [
                Command.create(
                    {
                        "po_line_id": line.id,
                        "qty_now": 0.0,
                    }
                )
                for line in self._pending_lines(project, order or None)
            ]
        return res

    def action_fill_all(self):
        """“Everything arrived”: puts the remaining quantity on every line."""
        self.ensure_one()
        for line in self.line_ids:
            line.qty_now = line.qty_remaining
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
            "name": self.env._("Receive"),
        }

    def action_receive(self):
        self.ensure_one()
        lines = self.line_ids.filtered(
            lambda l: float_compare(l.qty_now, 0.0, precision_digits=QTY_DIGITS) > 0
        )
        if not lines:
            raise UserError(self.env._("Enter how much arrived on which line."))
        for line in lines:
            if (
                float_compare(
                    line.qty_now, line.qty_remaining, precision_digits=QTY_DIGITS
                )
                > 0
            ):
                raise UserError(
                    self.env._(
                        "“%(product)s” (%(order)s): %(remaining)s is expected, you entered %(qty)s. "
                        "Order the extra quantity separately.",
                        product=line.product_id.display_name,
                        order=line.order_id.name,
                        remaining=f"{line.qty_remaining:g}",
                        qty=f"{line.qty_now:g}",
                    )
                )

        # Xizmatlar: qabul qilingan miqdor
        for line in lines.filtered(lambda l: l.product_id.type == "service"):
            po_line = line.po_line_id
            po_line.qty_received = po_line.qty_received + line.qty_now

        # Tovarlar: ombor kirim hujjatlari
        to_receive = defaultdict(float)
        for line in lines.filtered(lambda l: l.product_id.type != "service"):
            po_line = line.po_line_id
            remaining = line.qty_now
            moves = po_line.move_ids.filtered(
                lambda m: (
                    m.state not in ("done", "cancel") and m.picking_code == "incoming"
                )
            ).sorted("id")
            for move in moves:
                if float_is_zero(remaining, precision_digits=QTY_DIGITS):
                    break
                demand = move.product_uom._compute_quantity(
                    move.product_uom_qty, po_line.product_uom
                )
                take = min(remaining, demand)
                to_receive[move] += po_line.product_uom._compute_quantity(
                    take, move.product_uom
                )
                remaining -= take
            if not float_is_zero(remaining, precision_digits=QTY_DIGITS):
                raise UserError(
                    self.env._(
                        "No open receipt found for “%(product)s” (%(order)s).",
                        product=line.product_id.display_name,
                        order=line.order_id.name,
                    )
                )
        pickings = self.env["stock.move"].concat(*to_receive.keys()).picking_id
        for picking in pickings:
            for move in picking.move_ids.filtered(
                lambda m: m.state not in ("done", "cancel")
            ):
                quantity = to_receive.get(move, 0.0)
                move.quantity = quantity
                move.picked = not float_is_zero(quantity, precision_digits=QTY_DIGITS)
            picking.with_context(skip_backorder=True).button_validate()

        received = ", ".join(
            f"{l.product_id.display_name} {l.qty_now:g}" for l in lines
        )
        self.project_id.message_post(body=self.env._("Received: %s.", received))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": self.env._("Received: %s line(s)", len(lines)),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }


class ConstructionReceiveWizardLine(models.TransientModel):
    _name = "construction.receive.wizard.line"
    _description = "Receive for a Construction Project - Line"

    wizard_id = fields.Many2one(
        "construction.receive.wizard", required=True, ondelete="cascade"
    )
    po_line_id = fields.Many2one(
        "purchase.order.line", "Purchase Line", required=True, readonly=True
    )
    order_id = fields.Many2one(related="po_line_id.order_id", string="Order")
    partner_id = fields.Many2one(
        related="po_line_id.order_id.partner_id", string="Vendor"
    )
    product_id = fields.Many2one(related="po_line_id.product_id", string="Product")
    product_type = fields.Selection(related="po_line_id.product_id.type", string="Type")
    package_id = fields.Many2one(
        related="po_line_id.construction_package_id", string="Work Package"
    )
    uom_id = fields.Many2one(related="po_line_id.product_uom", string="Unit")
    qty_ordered = fields.Float(related="po_line_id.product_qty", string="Ordered")
    qty_received = fields.Float(related="po_line_id.qty_received", string="Received")
    qty_remaining = fields.Float(
        "Expected", compute="_compute_qty_remaining", digits="Product Unit of Measure"
    )
    qty_now = fields.Float("Arrived Now", digits="Product Unit of Measure")

    @api.depends("qty_ordered", "qty_received")
    def _compute_qty_remaining(self):
        for line in self:
            line.qty_remaining = max(line.qty_ordered - line.qty_received, 0.0)
