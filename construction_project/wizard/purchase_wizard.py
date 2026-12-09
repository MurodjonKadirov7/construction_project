from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class ConstructionPurchaseWizard(models.TransientModel):
    """Order from inside the project: a standard purchase order is created (with project, work
    package and cost category)."""

    _name = "construction.purchase.wizard"
    _description = "Purchase Order from a Construction Project"

    project_id = fields.Many2one(
        "construction.project", "Project", required=True, readonly=True
    )
    company_id = fields.Many2one(related="project_id.company_id")
    currency_id = fields.Many2one(related="project_id.currency_id")
    partner_id = fields.Many2one("res.partner", "Vendor", required=True)
    partner_ref = fields.Char(
        "Vendor Reference", help="Number of the vendor's invoice or quotation."
    )
    date_planned = fields.Datetime(
        "Expected Arrival", default=fields.Datetime.now, required=True
    )
    note = fields.Text("Notes")
    line_ids = fields.One2many(
        "construction.purchase.wizard.line", "wizard_id", "Lines"
    )
    amount_total = fields.Monetary("Total", compute="_compute_amount_total")

    @api.depends("line_ids.amount")
    def _compute_amount_total(self):
        for wiz in self:
            wiz.amount_total = sum(wiz.line_ids.mapped("amount"))

    def _create_order(self):
        self.ensure_one()
        self.project_id._check_open()
        if not self.line_ids:
            raise UserError(self.env._("Enter at least one line."))
        for line in self.line_ids:
            if float_compare(line.quantity, 0.0, precision_digits=3) <= 0:
                raise UserError(
                    self.env._(
                        "The quantity on line “%s” must be greater than zero.",
                        line.name,
                    )
                )
        return self.env["purchase.order"].create(
            {
                "partner_id": self.partner_id.id,
                "partner_ref": self.partner_ref,
                "construction_project_id": self.project_id.id,
                "company_id": self.company_id.id,
                "note": self.note,
                "order_line": [
                    Command.create(
                        {
                            "product_id": line.product_id.id,
                            "name": line.name,
                            "product_qty": line.quantity,
                            "uom_id": line.uom_id.id,
                            "price_unit": line.price_unit,
                            "date_planned": self.date_planned,
                            "construction_package_id": line.package_id.id,
                            "construction_category_id": line.category_id.id,
                        }
                    )
                    for line in self.line_ids
                ],
            }
        )

    def _done(self, order, confirmed):
        if confirmed:
            message = self.env._("%s: order confirmed", order.name)
        else:
            message = self.env._("%s: saved as a draft", order.name)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": message,
                "type": "success",
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def action_confirm(self):
        order = self._create_order()
        order.button_confirm()
        return self._done(order, True)

    def action_save_draft(self):
        order = self._create_order()
        order._construction_check_lines()
        return self._done(order, False)


class ConstructionPurchaseWizardLine(models.TransientModel):
    _name = "construction.purchase.wizard.line"
    _description = "Purchase Order from a Construction Project - Line"

    wizard_id = fields.Many2one(
        "construction.purchase.wizard", required=True, ondelete="cascade"
    )
    project_id = fields.Many2one(related="wizard_id.project_id")
    currency_id = fields.Many2one(related="wizard_id.currency_id")
    product_id = fields.Many2one(
        "product.product",
        "Product",
        required=True,
        domain="[('purchase_ok', '=', True)]",
    )
    is_storable = fields.Boolean(related="product_id.is_storable")
    name = fields.Char(
        "Description",
        compute="_compute_name",
        store=True,
        readonly=False,
        required=True,
        precompute=True,
    )
    quantity = fields.Float("Quantity", default=1.0, digits="Product Unit")
    uom_id = fields.Many2one(
        "uom.uom",
        "Unit",
        compute="_compute_uom_id",
        store=True,
        readonly=False,
        precompute=True,
    )
    price_unit = fields.Float(
        "Unit Price",
        compute="_compute_price_unit",
        store=True,
        readonly=False,
        digits="Product Price",
        precompute=True,
    )
    package_id = fields.Many2one(
        "mrp.production",
        "Work Package",
        domain="[('construction_project_id', '=', project_id), ('state', 'not in', ('done', 'cancel'))]",
        help="A material bought for this package is added to its components when received. A service "
        "goes to its cost.",
    )
    category_id = fields.Many2one(
        "construction.cost.category",
        "Cost Category",
        compute="_compute_category_id",
        store=True,
        readonly=False,
        precompute=True,
        domain="[('type', 'in', ('construction', 'equipment', 'service'))]",
        help="For equipment and services not linked to a work package.",
    )
    amount = fields.Monetary("Amount", compute="_compute_amount")

    # Alohida compute'lar: 20'da create'da umumiy compute maydonlaridan biri berilsa, qolganlari False
    # bo'ladi (orm/models.py _add_precomputed_values) - kategoriya berilganda tavsif bo'sh qolardi
    @api.depends("product_id")
    def _compute_name(self):
        for line in self:
            product = line.product_id
            line.name = product.display_name if product else line.name

    @api.depends("product_id")
    def _compute_uom_id(self):
        for line in self:
            product = line.product_id
            line.uom_id = product.uom_id if product else line.uom_id

    @api.depends("product_id")
    def _compute_category_id(self):
        for line in self:
            product = line.product_id
            category = (
                product.product_tmpl_id.with_company(
                    line.wizard_id.company_id
                ).construction_category_id
                if product and not product.is_storable
                else False
            )
            line.category_id = category or (
                line.category_id if product and not product.is_storable else False
            )

    @api.depends("product_id", "quantity", "uom_id", "wizard_id.partner_id")
    def _compute_price_unit(self):
        for line in self:
            product = line.product_id
            if not product:
                line.price_unit = 0.0
                continue
            seller = product._select_seller(
                partner_id=line.wizard_id.partner_id,
                quantity=line.quantity,
                uom_id=line.uom_id,
            )
            line.price_unit = (
                seller.price
                if seller
                else product.with_company(line.wizard_id.company_id).standard_price
            )

    @api.depends("quantity", "price_unit")
    def _compute_amount(self):
        for line in self:
            line.amount = line.quantity * line.price_unit
