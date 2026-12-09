from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

QTY_DIGITS = 3


def _location_stock(env, location, products=None):
    """Return ``{product: (quantity, reserved)}`` for the location and its children."""
    domain = [("location_id", "child_of", location.id)]
    if products is not None:
        domain.append(("product_id", "in", products.ids))
    return {
        product: (qty, reserved)
        for product, qty, reserved in env["stock.quant"]
        .sudo()
        ._read_group(domain, ["product_id"], ["quantity:sum", "reserved_quantity:sum"])
    }


class ConstructionPackageMaterialWizard(models.TransientModel):
    """Give a material waiting in the location to a work package (for example tiles left over from
    the Floor go to the Facade)."""

    _name = "construction.package.material.wizard"
    _description = "Add Material to a Work Package"

    production_id = fields.Many2one(
        "mrp.production", "Work Package", required=True, readonly=True
    )
    location_id = fields.Many2one(
        related="production_id.location_src_id", string="Location"
    )
    line_ids = fields.One2many(
        "construction.package.material.wizard.line",
        "wizard_id",
        "Materials in the Location",
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        production = self.env["mrp.production"].browse(
            res.get("production_id") or self.env.context.get("default_production_id")
        )
        if production and "line_ids" in fields_list:
            stock = _location_stock(self.env, production.location_src_id)
            res["line_ids"] = [
                Command.create({"product_id": product.id, "available": qty - reserved})
                for product, (qty, reserved) in sorted(
                    stock.items(), key=lambda i: i[0].display_name
                )
                if float_compare(qty - reserved, 0.0, precision_digits=QTY_DIGITS) > 0
            ]
        return res

    def action_add(self):
        self.ensure_one()
        production = self.production_id
        if production.state in ("done", "cancel"):
            raise UserError(self.env._("The work package is already closed."))
        lines = self.line_ids.filtered(
            lambda l: float_compare(l.quantity, 0.0, precision_digits=QTY_DIGITS) > 0
        )
        if not lines:
            raise UserError(self.env._("Enter how much of which material to give."))
        for line in lines:
            if (
                float_compare(
                    line.quantity, line.available, precision_digits=QTY_DIGITS
                )
                > 0
            ):
                raise UserError(
                    self.env._(
                        "“%(product)s”: %(available)s is free in the location, you entered %(qty)s.",
                        product=line.product_id.display_name,
                        available=f"{line.available:g}",
                        qty=f"{line.quantity:g}",
                    )
                )
        vals_list = []
        for line in lines:
            vals = production._get_move_raw_values(
                line.product_id, line.quantity, line.product_id.uom_id
            )
            vals["location_id"] = production.location_src_id.id
            vals_list.append(Command.create(vals))
        production.write({"move_raw_ids": vals_list})
        if production.state in ("confirmed", "progress", "to_close"):
            production.action_assign()
        production.message_post(
            body=self.env._(
                "Material added from the location: %s",
                ", ".join(f"{l.product_id.display_name} {l.quantity:g}" for l in lines),
            )
        )
        return {"type": "ir.actions.act_window_close"}


class ConstructionPackageMaterialWizardLine(models.TransientModel):
    _name = "construction.package.material.wizard.line"
    _description = "Add Material to a Work Package - Line"

    wizard_id = fields.Many2one(
        "construction.package.material.wizard", required=True, ondelete="cascade"
    )
    product_id = fields.Many2one(
        "product.product", "Material", required=True, readonly=True
    )
    uom_id = fields.Many2one(related="product_id.uom_id", string="Unit")
    available = fields.Float("Free Quantity", digits="Product Unit", readonly=True)
    quantity = fields.Float("Give", digits="Product Unit")


class ConstructionPackageFinishWizard(models.TransientModel):
    """Finish a work package: enter how much material was actually consumed. Leftover material
    stays in the project location; services are added to the package cost."""

    _name = "construction.package.finish.wizard"
    _description = "Finish a Work Package"

    production_id = fields.Many2one(
        "mrp.production", "Work Package", required=True, readonly=True
    )
    currency_id = fields.Many2one(related="production_id.construction_currency_id")
    service_cost = fields.Monetary(
        related="production_id.construction_service_cost", string="Services (received)"
    )
    line_ids = fields.One2many(
        "construction.package.finish.wizard.line", "wizard_id", "Material Consumption"
    )

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        production = self.env["mrp.production"].browse(
            res.get("production_id") or self.env.context.get("default_production_id")
        )
        if production and "line_ids" in fields_list:
            moves = production.move_raw_ids.filtered(
                lambda m: m.state not in ("done", "cancel")
            )
            stock = _location_stock(
                self.env, production.location_src_id, moves.product_id
            )
            lines = []
            for move in moves:
                qty, reserved = stock.get(move.product_id, (0.0, 0.0))
                # Shu paket uchun band qilingani ham ishlatsa bo'ladigan miqdor
                available = qty - reserved + move.quantity
                lines.append(
                    Command.create(
                        {
                            "move_id": move.id,
                            "available": available,
                            "consumed": min(move.product_uom_qty, max(available, 0.0)),
                        }
                    )
                )
            res["line_ids"] = lines
        return res

    def action_finish(self):
        self.ensure_one()
        production = self.production_id
        if production.state in ("done", "cancel"):
            raise UserError(self.env._("The work package is already closed."))
        for line in self.line_ids:
            if float_compare(line.consumed, 0.0, precision_digits=QTY_DIGITS) < 0:
                raise UserError(self.env._("Consumption cannot be negative."))
            if (
                float_compare(
                    line.consumed, line.available, precision_digits=QTY_DIGITS
                )
                > 0
            ):
                raise UserError(
                    self.env._(
                        "“%(product)s”: %(available)s is in the location, %(qty)s entered as consumed.",
                        product=line.product_id.display_name,
                        available=f"{line.available:g}",
                        qty=f"{line.consumed:g}",
                    )
                )
        production.action_assign()
        production.qty_producing = production.product_qty
        production._set_qty_producing()
        for line in self.line_ids:
            line.move_id.quantity = line.consumed
            line.move_id.picked = True
        # Haqiqiy sarf shu oynada kiritildi: 20'da BoM'siz MO ham sarfni rejaga solishtiradi va ogohlantirish
        # oynasini qaytaradi (mrp/models/mrp_production.py:1923-1948), shuning uchun skip_consumption (:1893)
        res = production.with_context(skip_consumption=True).button_mark_done()
        if production.state != "done":
            return res
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": self.env._(
                    "%s finished", production.product_id.display_name
                ),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }


class ConstructionPackageFinishWizardLine(models.TransientModel):
    _name = "construction.package.finish.wizard.line"
    _description = "Finish a Work Package - Line"

    wizard_id = fields.Many2one(
        "construction.package.finish.wizard", required=True, ondelete="cascade"
    )
    move_id = fields.Many2one("stock.move", "Component", required=True, readonly=True)
    product_id = fields.Many2one(related="move_id.product_id", string="Material")
    uom_id = fields.Many2one(related="move_id.uom_id", string="Unit")
    planned = fields.Float(related="move_id.product_uom_qty", string="Planned")
    available = fields.Float("In the Location", digits="Product Unit", readonly=True)
    consumed = fields.Float("Actually Consumed", digits="Product Unit")


class ConstructionPackageServiceWizard(models.TransientModel):
    """Give a project service not yet given to any work package (or a part of it) to a package -
    like the “free quantity in the location” of a material."""

    _name = "construction.package.service.wizard"
    _description = "Add Service to a Work Package"

    production_id = fields.Many2one(
        "mrp.production", "Work Package", required=True, readonly=True
    )
    line_ids = fields.One2many(
        "construction.package.service.wizard.line", "wizard_id", "Free Services"
    )

    @api.model
    def _free_lines(self, production):
        lines = self.env["purchase.order.line"].search(
            [
                (
                    "order_id.construction_project_id",
                    "=",
                    production.construction_project_id.id,
                ),
                ("order_id.state", "in", ("purchase", "done")),
                ("display_type", "=", False),
                ("product_id", "!=", False),
                ("product_id.is_storable", "=", False),
                ("construction_package_id", "=", False),
                # faqat qurilish xizmatlari: dizayn, reklama, jihozlar paketlarga berilmaydi
                ("construction_category_id.type", "=", "construction"),
            ],
            order="order_id, sequence, id",
        )
        return lines.filtered(lambda l: l._construction_free_ratio() > 0.00005)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        production = self.env["mrp.production"].browse(
            res.get("production_id") or self.env.context.get("default_production_id")
        )
        if production and "line_ids" in fields_list:
            res["line_ids"] = [
                Command.create({"po_line_id": line.id, "percent": 0.0})
                for line in self._free_lines(production)
            ]
        return res

    def action_add(self):
        self.ensure_one()
        production = self.production_id
        if production.state in ("done", "cancel"):
            raise UserError(self.env._("The work package is already closed."))
        lines = self.line_ids.filtered(
            lambda l: float_compare(l.percent, 0.0, precision_digits=2) > 0
        )
        if not lines:
            raise UserError(
                self.env._(
                    "Enter what percentage of which service goes to this package."
                )
            )
        Share = self.env["construction.service.share"]
        for line in lines:
            po_line = line.po_line_id
            free = po_line._construction_free_ratio() * 100.0
            if float_compare(line.percent, free, precision_digits=2) > 0:
                raise UserError(
                    self.env._(
                        "“%(product)s” (%(order)s): %(free)s%% is free, you entered %(percent)s%%.",
                        product=po_line.product_id.display_name,
                        order=po_line.order_id.name,
                        free=f"{free:g}",
                        percent=f"{line.percent:g}",
                    )
                )
            share = po_line.construction_share_ids.filtered(
                lambda u: u.package_id == production
            )
            if share:
                share.percent += line.percent
            else:
                Share.create(
                    {
                        "line_id": po_line.id,
                        "package_id": production.id,
                        "percent": line.percent,
                    }
                )
        production.message_post(
            body=self.env._(
                "Service added: %s",
                ", ".join(
                    f"{l.po_line_id.product_id.display_name} ({l.po_line_id.order_id.name}) {l.percent:g}%"
                    for l in lines
                ),
            )
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": self.env._("%s service(s) given to the package", len(lines)),
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }


class ConstructionPackageServiceWizardLine(models.TransientModel):
    _name = "construction.package.service.wizard.line"
    _description = "Add Service to a Work Package - Line"

    wizard_id = fields.Many2one(
        "construction.package.service.wizard", required=True, ondelete="cascade"
    )
    po_line_id = fields.Many2one(
        "purchase.order.line", "Purchase Line", required=True, readonly=True
    )
    order_id = fields.Many2one(related="po_line_id.order_id", string="Order")
    partner_id = fields.Many2one(
        related="po_line_id.order_id.partner_id", string="Vendor"
    )
    product_id = fields.Many2one(related="po_line_id.product_id", string="Service")
    currency_id = fields.Many2one(related="po_line_id.construction_currency_id")
    contract_amount = fields.Monetary(
        related="po_line_id.construction_contract_amount", string="Contract"
    )
    done_amount = fields.Monetary(
        related="po_line_id.construction_received_amount", string="Done"
    )
    remaining_amount = fields.Monetary(
        "Left to Do", compute="_compute_remaining_amount"
    )
    free_percent = fields.Float(
        related="po_line_id.construction_free_percent", string="Free Share (%)"
    )
    percent = fields.Float("To This Package (%)", digits=(5, 2))

    @api.depends("contract_amount", "done_amount")
    def _compute_remaining_amount(self):
        for line in self:
            line.remaining_amount = line.contract_amount - line.done_amount
