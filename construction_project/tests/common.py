from odoo import Command
from odoo.tests import Form, new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class ConstructionCommon(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        company = cls.env.company
        cls.manager = cls.env.user
        cls.manager.group_ids = [Command.link(cls.env.ref(xmlid).id) for xmlid in (
            'construction_project.group_construction_manager', 'purchase.group_purchase_manager',
            'stock.group_stock_manager', 'mrp.group_mrp_manager')]
        cls.pm = new_test_user(
            cls.env, login='construction_pm', groups='construction_project.group_construction_user',
            company_id=company.id, company_ids=[Command.set(company.ids)])
        cls.accountant = new_test_user(
            cls.env, login='construction_accountant', groups='account.group_account_invoice',
            company_id=company.id, company_ids=[Command.set(company.ids)])
        cls.env['construction.project']._setup_product_categories()

        Category = cls.env['construction.cost.category']
        cls.c_construction = Category.create(
            {'name': 'Construction (test)', 'type': 'construction', 'company_id': company.id})
        cls.c_equipment = Category.create({'name': 'Equipment (test)', 'type': 'equipment', 'company_id': company.id})
        cls.c_advertising = Category.create(
            {'name': 'Advertising (test)', 'type': 'service', 'company_id': company.id})

        Product = cls.env['product.product']
        material_categ = cls.env.ref('construction_project.product_category_material')
        no_tax = {'supplier_taxes_id': [Command.clear()], 'taxes_id': [Command.clear()]}
        cls.tile = Product.create({'name': 'Tile (test)', 'type': 'consu', 'is_storable': True,
                                   'categ_id': material_categ.id, **no_tax})
        cls.glue = Product.create({'name': 'Glue (test)', 'type': 'consu', 'is_storable': True,
                                   'categ_id': material_categ.id, **no_tax})
        cls.labour = Product.create({'name': 'Contractor labour (test)', 'type': 'service', **no_tax})
        cls.banner = Product.create({'name': 'Banner (test)', 'type': 'service', **no_tax})
        cls.banner.product_tmpl_id.with_company(company).construction_category_id = cls.c_advertising
        cls.shelf = Product.create({'name': 'Shelf (test)', 'type': 'consu', 'is_storable': False, **no_tax})

        cls.supplier = cls.partner_a
        cls.contractor = cls.env['res.partner'].create({'name': 'Contractor Bob (test)'})

        cls.project = cls.env['construction.project'].with_user(cls.pm).create({
            'name': 'Downtown branch (test)',
            'code': 'DT-T',
            'budget_line_ids': [
                Command.create({'category_id': cls.c_construction.id, 'amount': 5_000.0}),
                Command.create({'category_id': cls.c_equipment.id, 'amount': 2_000.0}),
            ],
        })

    # ------------------------------------------------------------------
    # Yordamchilar
    # ------------------------------------------------------------------
    def _po(self, lines, partner=None):
        order = self.env['purchase.order'].with_user(self.pm).create({
            'partner_id': (partner or self.supplier).id,
            'construction_project_id': self.project.id,
            'order_line': [Command.create({'product_id': product.id, 'product_qty': qty, 'price_unit': price, **extra})
                           for product, qty, price, extra in lines],
        })
        order.button_confirm()
        return order

    def _receive(self, order):
        for picking in order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')):
            for move in picking.move_ids:
                move.quantity = move.product_uom_qty
                move.picked = True
            picking.button_validate()

    def _new_package(self, name='Roof'):
        action = self.env['construction.package.wizard'].with_user(self.pm).create({
            'project_id': self.project.id, 'name': name, 'category_id': self.c_construction.id}).action_create()
        return self.env['mrp.production'].browse(action['res_id'])

    def _finish(self, production):
        production.action_assign()
        with Form(production) as form:
            form.qty_producing = 1
        production.move_raw_ids.picked = True
        res = production.button_mark_done()
        self.assertIs(res, True, "The package must be finished (no extra dialog may open)")

    def _scrap(self, product, qty):
        """Write off material left in the project location. Odoo 20 has no stock.scrap model: a scrap is a
        stock.move with is_scrap (stock/models/stock_move.py:139, :2964; stock/tests/test_move.py:4477-4482)."""
        location = self.project.sudo().material_location_id
        return self.env['stock.move'].create({
            'is_scrap': True, 'product_id': product.id, 'quantity': qty,
            'location_id': location.id, 'location_dest_id': self.env.company.scrap_location_id.id,
        })._action_scrap()

    def _project(self):
        self.env.invalidate_all()
        return self.project

    def _payment(self, partner, amount, journal=None, **vals):
        payment = self.env['account.payment'].create({
            'payment_type': 'outbound', 'partner_type': 'supplier', 'partner_id': partner.id,
            'amount': amount, 'journal_id': (journal or self.company_data['default_journal_bank']).id, **vals})
        payment.action_post()
        return payment

    def _cash_payment(self, partner, amount, **vals):
        return self._payment(partner, amount, journal=self.company_data['default_journal_cash'], **vals)
