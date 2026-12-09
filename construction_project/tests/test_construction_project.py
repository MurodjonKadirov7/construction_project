from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, tagged

from .common import ConstructionCommon


@tagged('post_install', '-at_install')
class TestConstructionProject(ConstructionCommon):

    def test_01_project_gets_locations_and_analytic(self):
        project = self.project.sudo()
        self.assertTrue(project.analytic_account_id)
        self.assertEqual(project.material_location_id.usage, 'internal')
        self.assertTrue(project.material_location_id.is_construction_material)
        self.assertEqual(project.material_location_id.location_id, project.location_id)
        self.assertEqual(project.package_location_id.location_id, project.location_id)
        self.assertTrue(project.location_id.location_id.is_construction_root)
        warehouse = self.env['stock.warehouse'].search([('company_id', '=', project.company_id.id)], limit=1)
        self.assertFalse(project.material_location_id._child_of(warehouse.lot_stock_id),
                         "Project materials must not be inside the main Stock")

    def test_02_material_purchase_goes_to_project_location(self):
        order = self._po([(self.tile, 130, 9.0, {})])
        self.assertEqual(order.picking_ids.location_dest_id, self.project.sudo().material_location_id)
        self._receive(order)
        quant = self.env['stock.quant'].search([
            ('product_id', '=', self.tile.id), ('location_id', '=', self.project.sudo().material_location_id.id)])
        self.assertEqual(quant.quantity, 130)
        self.assertFalse(order.order_line.analytic_distribution, "Materials get no analytic")
        project = self._project()
        self.assertEqual(project.state, 'progress')
        self.assertAlmostEqual(project.received_total, 1_170)
        self.assertAlmostEqual(project.material_received, 1_170)
        self.assertAlmostEqual(project.material_on_hand, 1_170)
        self.assertAlmostEqual(project.actual_total, 0.0, msg="Not a cost until a package consumes it")
        self.assertAlmostEqual(project.debt_total, 1_170)

        self.env.flush_all()
        rows = self.env['construction.vendor.ledger'].search([('project_id', '=', project.id)])
        self.assertEqual(rows.mapped('doc_type'), ['receipt'])
        self.assertAlmostEqual(rows.received, 1_170)

    def test_03_direct_costs_get_analytic_and_budget(self):
        order = self._po([
            (self.banner, 1, 300.0, {}),
            (self.shelf, 4, 250.0, {'construction_category_id': self.c_equipment.id}),
        ])
        banner_line = order.order_line.filtered(lambda l: l.product_id == self.banner)
        self.assertEqual(banner_line.construction_category_id, self.c_advertising, "Category comes from the product")
        analytic_id = str(self.project.sudo().analytic_account_id.id)
        for line in order.order_line:
            self.assertEqual(line.analytic_distribution, {analytic_id: 100})
        banner_line.qty_received = 1
        self._receive(order)
        project = self._project()
        self.assertAlmostEqual(project.direct_cost, 1_300)
        self.assertAlmostEqual(project.material_received, 0.0, msg="Equipment in the location is not material")
        self.assertAlmostEqual(project.actual_total, 1_300)
        self.assertAlmostEqual(project.unbudgeted_total, 300, msg="Advertising has no budget line")
        self.env.flush_all()
        by_category = {r.category_id: r for r in self.env['construction.budget.report'].search(
            [('project_id', '=', project.id)])}
        self.assertAlmostEqual(by_category[self.c_equipment].actual, 1_000)
        self.assertAlmostEqual(by_category[self.c_advertising].actual, 300)

    def test_04_package_collects_materials_and_services(self):
        roof = self._new_package('Roof')
        self.assertEqual(roof.construction_project_id, self.project)
        self.assertEqual(roof.location_src_id, self.project.sudo().material_location_id)
        self.assertEqual(roof.location_dest_id, self.project.sudo().package_location_id)

        materials = self._po([
            (self.tile, 120, 9.0, {'construction_package_id': roof.id}),
            (self.glue, 10, 6.0, {}),  # paketga bog'lanmagan - lokatsiyada qoladi
        ])
        self._receive(materials)
        self.assertEqual(roof.move_raw_ids.product_id, self.tile, "Goods bought for the package become components")
        self.assertEqual(roof.move_raw_ids.product_uom_qty, 120)

        service = self._po([(self.labour, 1, 960.0, {'construction_package_id': roof.id})], partner=self.contractor)
        service.order_line.qty_received = 1
        project = self._project()
        self.assertAlmostEqual(project.package_wip_cost, 960)

        self._finish(roof)
        self.assertEqual(roof.state, 'done')
        self.assertAlmostEqual(roof.construction_material_cost, 1_080)
        self.assertAlmostEqual(roof.construction_service_cost, 960)
        self.assertAlmostEqual(roof.construction_total_cost, 2_040)

        project = self._project()
        self.assertAlmostEqual(project.package_done_cost, 2_040)
        self.assertAlmostEqual(project.package_wip_cost, 0.0)
        self.assertAlmostEqual(project.actual_total, 2_040)
        self.assertAlmostEqual(project.material_received, 1_140)
        self.assertAlmostEqual(project.material_used, 1_080)
        self.assertAlmostEqual(project.material_on_hand, 60, msg="Only the glue not linked to a package is left")
        budget = project.budget_line_ids.filtered(lambda b: b.category_id == self.c_construction)
        self.assertAlmostEqual(budget.actual, 2_040)

    def test_05_payments_and_vendor_ledger(self):
        order = self._po([(self.tile, 100, 10.0, {})])
        self._cash_payment(self.supplier, 600.0, construction_project_id=self.project.id,
                           construction_purchase_id=order.id)
        self._payment(self.supplier, 900.0, construction_project_id=self.project.id,
                      construction_purchase_id=order.id)
        self._cash_payment(self.supplier, 50.0)  # loyihasiz to'lov - hisobga kirmaydi
        project = self._project()
        self.assertAlmostEqual(project.paid_total, 1_500)
        self.assertAlmostEqual(project.advance_total, 1_500, msg="An advance until the goods arrive")
        self.assertEqual(project.payment_count, 2)
        self.assertAlmostEqual(order.construction_paid_amount, 1_500)
        self._receive(order)
        project = self._project()
        self.assertAlmostEqual(project.advance_total, 500)
        self.assertAlmostEqual(project.ordered_total, 1_000)
        rows = self.env['construction.vendor.ledger'].search(
            [('project_id', '=', project.id), ('partner_id', '=', self.supplier.id)], order='date, id')
        self.assertEqual(sorted(rows.mapped('doc_type')), ['payment', 'payment', 'receipt'])
        self.assertAlmostEqual(sum(rows.mapped('received')) - sum(rows.mapped('paid')), -500)
        self.assertEqual(rows.filtered('is_payment').purchase_id, order)

        wizard = self.env['construction.statement.wizard'].create(
            {'project_id': project.id, 'partner_id': self.supplier.id})
        [(partner, opening, period, paid, received, closing)] = wizard._rows_by_partner()
        self.assertEqual(partner, self.supplier)
        self.assertAlmostEqual(closing, -500)
        self.assertTrue(wizard.action_print())

    def test_06_project_tag_can_change_after_posting(self):
        other = self.env['construction.project'].create({'name': 'Uptown branch (test)'})
        payment = self._cash_payment(self.contractor, 300.0, construction_project_id=self.project.id)
        self.assertIn(payment.state, ('in_process', 'paid'))
        self.assertAlmostEqual(self._project().paid_total, 300)

        # O'zgarish tarixi (tracking) test muhitida o'chirilgan; maydonda tracking=True borligini tekshiramiz
        self.assertTrue(payment._fields['construction_project_id'].tracking)
        payment.construction_project_id = other
        self.env.invalidate_all()
        self.assertEqual(payment.construction_project_id, other)
        self.assertAlmostEqual(self._project().paid_total, 0.0)
        self.assertAlmostEqual(other.paid_total, 300)

        bank = self._payment(self.contractor, 200.0, construction_project_id=self.project.id)
        bank.construction_project_id = other
        self.env.invalidate_all()
        self.assertAlmostEqual(other.paid_total, 500)

    def test_07_storable_product_must_use_average_cost(self):
        standard = self.env['product.product'].create({
            'name': 'Standard price (test)', 'type': 'consu', 'is_storable': True,
            'categ_id': self.env.ref('product.product_category_all').id})
        standard.categ_id.with_company(self.env.company).property_cost_method = 'standard'
        order = self.env['purchase.order'].with_user(self.pm).create({
            'partner_id': self.supplier.id, 'construction_project_id': self.project.id,
            'order_line': [Command.create({'product_id': standard.id, 'product_qty': 1, 'price_unit': 5})]})
        with self.assertRaises(UserError):
            order.button_confirm()

    def test_08_package_line_must_belong_to_project(self):
        roof = self._new_package('Roof')
        other = self.env['construction.project'].create({'name': 'Other project (test)'})
        order = self.env['purchase.order'].create({
            'partner_id': self.supplier.id, 'construction_project_id': other.id,
            'order_line': [Command.create({'product_id': self.tile.id, 'product_qty': 1, 'price_unit': 5,
                                           'construction_package_id': roof.id})]})
        with self.assertRaises(UserError):
            order.button_confirm()

    def test_09_close_blocked_by_open_package_and_stock(self):
        roof = self._new_package('Roof')
        self._receive(self._po([(self.tile, 10, 9.0, {'construction_package_id': roof.id}),
                                (self.glue, 2, 6.0, {})]))
        wizard = self.env['construction.project.close.wizard'].create({'project_id': self.project.id})
        self.assertTrue(wizard.has_blockers)
        with self.assertRaises(UserError):
            wizard.action_close()

        self._finish(roof)
        wizard = self.env['construction.project.close.wizard'].create({'project_id': self.project.id})
        self.assertTrue(wizard.has_blockers, "The glue is still in the location")

        # Qolgan yelimni hisobdan chiqarish (scrap) - lokatsiya bo'shaydi
        scrap = self.env['stock.scrap'].create({
            'product_id': self.glue.id, 'scrap_qty': 2,
            'location_id': self.project.sudo().material_location_id.id})
        scrap.action_validate()
        wizard = self.env['construction.project.close.wizard'].create({'project_id': self.project.id})
        self.assertFalse(wizard.has_blockers)
        self.assertTrue(wizard.has_warnings, "The supplier is not paid")
        wizard.confirm_warnings = True
        wizard.action_close()
        self.assertEqual(self.project.state, 'done')

    def test_10_everything_from_the_project_form(self):
        """Order, receive, give material to a package and finish - all from inside the project."""
        project = self.project.with_user(self.pm)
        floor = self._new_package('Floor')
        facade = self._new_package('Facade')

        # 1. Xarid buyurtmasi (oynadan)
        action = project.action_new_purchase()
        wizard = self.env[action['res_model']].with_user(self.pm).with_context(action['context']).create({
            'partner_id': self.supplier.id,
            'line_ids': [
                Command.create({'product_id': self.tile.id, 'quantity': 130, 'price_unit': 9,
                                'package_id': floor.id}),
                Command.create({'product_id': self.banner.id, 'quantity': 1, 'price_unit': 300}),
            ],
        })
        self.assertEqual(wizard.line_ids[1].category_id, self.c_advertising)
        wizard.action_confirm()
        order = project.purchase_ids
        self.assertEqual(order.state, 'purchase')
        self.assertEqual(order.order_line[0].construction_package_id, floor)

        # 2. Qisman qabul: 80 m² kafel va banner
        receive = self.env['construction.receive.wizard'].with_user(self.pm).with_context(
            default_project_id=project.id).create({})
        self.assertEqual(len(receive.line_ids), 2)
        for line in receive.line_ids:
            line.qty_now = 80 if line.product_id == self.tile else 1
        receive.action_receive()
        tile_line = order.order_line.filtered(lambda l: l.product_id == self.tile)
        self.assertEqual(tile_line.qty_received, 80)
        self.assertEqual(order.order_line.filtered(lambda l: l.product_id == self.banner).qty_received, 1)
        self.assertEqual(sum(floor.move_raw_ids.mapped('product_uom_qty')), 80)
        self.assertTrue(order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')),
                        "A receipt for the remaining 50 m² must stay open")

        # Qolgani: “Everything Arrived”
        receive = self.env['construction.receive.wizard'].with_user(self.pm).with_context(
            default_project_id=project.id).create({})
        receive.action_fill_all()
        self.assertEqual(receive.line_ids.qty_now, 50)
        receive.action_receive()
        self.assertEqual(tile_line.qty_received, 130)
        self.assertEqual(sum(floor.move_raw_ids.mapped('product_uom_qty')), 130)
        with self.assertRaises(UserError):
            project.action_receive()

        # 3. Floor: 120 m² ishlatildi, 10 m² lokatsiyada qoldi
        action = floor.with_user(self.pm).action_construction_finish()
        finish = self.env[action['res_model']].with_user(self.pm).with_context(action['context']).create({})
        self.assertEqual(finish.line_ids.consumed, 130)
        finish.line_ids.consumed = 120
        finish.action_finish()
        self.assertEqual(floor.state, 'done')
        self.assertAlmostEqual(floor.construction_material_cost, 1_080)

        # 4. Ortgan kafelni Facade'ga berish va yakunlash
        action = facade.with_user(self.pm).action_construction_add_material()
        material = self.env[action['res_model']].with_user(self.pm).with_context(action['context']).create({})
        self.assertEqual(material.line_ids.product_id, self.tile)
        self.assertEqual(material.line_ids.available, 10)
        material.line_ids.quantity = 11
        with self.assertRaises(UserError):
            material.action_add()
        material.line_ids.quantity = 10
        material.action_add()
        action = facade.with_user(self.pm).action_construction_finish()
        self.env[action['res_model']].with_user(self.pm).with_context(action['context']).create({}).action_finish()
        self.assertEqual(facade.state, 'done')
        self.assertAlmostEqual(facade.construction_material_cost, 90)

        project = self._project()
        self.assertAlmostEqual(project.material_on_hand, 0.0)
        self.assertFalse(project.material_quant_ids)
        self.assertAlmostEqual(project.actual_total, 1_080 + 90 + 300)

    def test_11_service_split_between_packages(self):
        """One contractor does both the roof and the floor: the service is split by percentage, the done
        part goes to the packages' cost and the rest to “left to do”; a service received after a package
        is finished is added to that package, and nothing is counted twice."""
        roof, floor = self._new_package('Roof'), self._new_package('Floor')
        self._receive(self._po([(self.tile, 10, 9.0, {'construction_package_id': roof.id})]))

        with self.assertRaises(ValidationError, msg="Shares do not exceed 100%"):
            self._po([(self.labour, 10, 100.0, {'construction_share_ids': [
                Command.create({'package_id': roof.id, 'percent': 60}),
                Command.create({'package_id': floor.id, 'percent': 50})]})], partner=self.contractor)
        with self.assertRaises(UserError, msg="The part below 100% needs a cost category"):
            self._po([(self.labour, 10, 100.0, {'construction_share_ids': [
                Command.create({'package_id': roof.id, 'percent': 60}),
                Command.create({'package_id': floor.id, 'percent': 30})]})], partner=self.contractor)
        with self.assertRaises(ValidationError, msg="A package or a percentage split - one of them"):
            self._po([(self.labour, 10, 100.0, {'construction_package_id': roof.id, 'construction_share_ids': [
                Command.create({'package_id': roof.id, 'percent': 100})]})], partner=self.contractor)

        order = self._po([(self.labour, 10, 100.0, {'construction_share_ids': [
            Command.create({'package_id': roof.id, 'percent': 60}),
            Command.create({'package_id': floor.id, 'percent': 40})]})], partner=self.contractor)
        line = order.order_line
        self.assertIn('Roof 60%', line.construction_package_text)
        self.assertIn('Floor 40%', line.construction_package_text)
        self.assertEqual(line.action_construction_split()['res_id'], line.id)

        # 10 tadan 4 tasi bajarildi
        line.qty_received = 4
        self.env.invalidate_all()
        self.assertAlmostEqual(roof.construction_service_cost, 240)
        self.assertAlmostEqual(roof.construction_service_pending, 360)
        self.assertAlmostEqual(floor.construction_service_cost, 160)
        self.assertAlmostEqual(floor.construction_service_pending, 240)
        self.assertAlmostEqual(roof.construction_material_pending, 90, msg="Tile in the components, not consumed")
        self.assertAlmostEqual(roof.construction_expected_cost, 90 + 600)

        # To'lov buyurtmaga - qatorlar va paketlarga summasiga mutanosib taqsimlanadi
        self._cash_payment(self.contractor, 300.0, construction_project_id=self.project.id,
                           construction_purchase_id=order.id)
        rows = self.env['construction.service.report'].search([('project_id', '=', self.project.id)])
        by_package = {row.package_id: row for row in rows}
        self.assertEqual(set(by_package), {roof, floor})
        self.assertAlmostEqual(by_package[roof].contract_amount, 600)
        self.assertAlmostEqual(by_package[roof].done_amount, 240)
        self.assertAlmostEqual(by_package[roof].remaining_amount, 360)
        self.assertAlmostEqual(by_package[roof].qty_done, 2.4)
        self.assertAlmostEqual(by_package[roof].paid_amount, 180)
        self.assertAlmostEqual(by_package[roof].debt, 60)
        self.assertAlmostEqual(by_package[floor].debt, 160 - 120)
        self.assertEqual(self._project().service_report_ids, rows)

        # Roof yopiladi: 90 material + 240 xizmat
        self._finish(roof)
        self.assertAlmostEqual(roof.construction_service_at_done, 240)
        self.assertAlmostEqual(roof.construction_total_cost, 330)

        # Qolgan ish keyin bajarildi - roof ulushi yopilgan paketga qo'shiladi
        line.qty_received = 10
        self.env.invalidate_all()
        self.assertAlmostEqual(roof.construction_service_cost, 600)
        self.assertAlmostEqual(roof.construction_service_pending, 0)
        self.assertAlmostEqual(roof.construction_total_cost, 90 + 600)
        self.assertAlmostEqual(floor.construction_total_cost, 400)

        project = self._project()
        self.assertAlmostEqual(project.actual_total, 690 + 400)
        report = self.env['construction.budget.report'].search(
            [('project_id', '=', project.id), ('category_id', '=', self.c_construction.id)])
        self.assertAlmostEqual(report.actual, 1_090, msg="Report and project form agree")

    def test_12_free_service_given_to_package_later(self):
        """A contractor contract for the whole shop: the service is bought without a package in the
        construction category and given to packages by percentage later with “Add Service”."""
        roof = self._new_package('Roof')
        order = self._po([(self.labour, 1, 2_000.0, {'construction_category_id': self.c_construction.id})],
                         partner=self.contractor)
        line = order.order_line
        self.assertAlmostEqual(line.construction_free_percent, 100)

        wizard = self.env['construction.package.service.wizard'].with_user(self.pm).with_context(
            default_production_id=roof.id).create({'production_id': roof.id})
        self.assertEqual(wizard.line_ids.po_line_id, line, "The free service is in the list")
        wizard.line_ids.percent = 120
        with self.assertRaises(UserError, msg="No more than the free share"):
            wizard.action_add()
        wizard.line_ids.percent = 30
        wizard.action_add()
        self.assertEqual(line.construction_share_ids.package_id, roof)
        self.assertAlmostEqual(line.construction_free_percent, 70)
        self.assertIn('not given 70%', line.construction_package_text)

        # Ikkinchi marta - mavjud ulush ko'payadi
        wizard = self.env['construction.package.service.wizard'].with_context(
            default_production_id=roof.id).create({'production_id': roof.id})
        wizard.line_ids.percent = 10
        wizard.action_add()
        self.assertEqual(len(line.construction_share_ids), 1)
        self.assertAlmostEqual(line.construction_share_ids.percent, 40)

        line.qty_received = 0.5  # ishning yarmi bajarildi: 1 000
        self.env.invalidate_all()
        self.assertAlmostEqual(roof.construction_service_cost, 400)
        self.assertAlmostEqual(roof.construction_service_pending, 400)
        self.assertAlmostEqual(line.construction_share_ids.done_amount, 400)

        rows = self.env['construction.service.report'].search([('project_id', '=', self.project.id)])
        free = rows.filtered(lambda r: not r.package_id)
        self.assertTrue(free.unassigned, "A free share in a construction category must be given to a package")
        self.assertEqual(free.package_name, "Not given to a package")
        given = rows - free
        self.assertFalse(given.unassigned)
        self.assertEqual(given.package_name, roof.product_id.name)
        self.assertAlmostEqual(free.share, 60)
        self.assertAlmostEqual(free.done_amount, 600)
        self.assertAlmostEqual(sum(rows.mapped('contract_amount')), 2_000)

        project = self._project()
        self.assertAlmostEqual(project.package_wip_cost, 400)
        self.assertAlmostEqual(project.direct_cost, 600, msg="The free share stays in the category")
        self.assertAlmostEqual(project.actual_total, 1_000, msg="Nothing is counted twice")
        report = self.env['construction.budget.report'].search(
            [('project_id', '=', project.id), ('category_id', '=', self.c_construction.id)])
        self.assertAlmostEqual(report.actual, 1_000)

    def test_13_receipt_in_purchase_unit_of_measure(self):
        """Bought in boxes of 10, stocked in units: the warehouse move is in the product unit
        (stock/models/product.py _adjust_uom_quantities), the vendor ledger must still show the
        order amount."""
        # 18: kattaroq birlik category_id + uom_type + factor_inv bilan (stock/tests/common.py:72-77)
        box = self.env['uom.uom'].create({
            'name': 'Box of 10 (test)', 'category_id': self.tile.uom_id.category_id.id,
            'uom_type': 'bigger', 'factor_inv': 10})
        order = self._po([(self.tile, 3, 90.0, {'product_uom': box.id})])
        self.assertEqual(order.picking_ids.move_ids.product_uom, self.tile.uom_id)
        self.assertEqual(order.picking_ids.move_ids.product_uom_qty, 30)
        self._receive(order)
        project = self._project()
        self.assertAlmostEqual(project.material_received, 270)
        self.assertAlmostEqual(project.received_total, 270, msg="3 boxes x 90, not 30 units x 90")
        self.env.flush_all()
        row = self.env['construction.vendor.ledger'].search(
            [('project_id', '=', project.id), ('doc_type', '=', 'receipt')])
        self.assertAlmostEqual(row.received, 270)
        self.assertAlmostEqual(project.debt_total, 270)

    def test_14_project_in_company_without_warehouse(self):
        """Without a warehouse the project root location goes under “Physical Locations”, where Odoo 18
        puts warehouse view locations (stock_warehouse.py)."""
        company = self.env['res.company'].create({'name': 'No warehouse (test)'})
        self.env.user.company_ids |= company
        self.env['stock.warehouse'].search([('company_id', '=', company.id)]).active = False
        self.assertFalse(self.env['stock.warehouse'].search([('company_id', '=', company.id)]))
        root = self.env['construction.project']._locations_root(company)
        self.assertTrue(root.is_construction_root)
        self.assertEqual(root.location_id, self.env.ref('stock.stock_location_locations'))
        self.assertEqual(root.usage, 'view')
        self.assertEqual(self.env['construction.project']._locations_root(company), root, "Found again, not duplicated")
        project = self.env['construction.project'].with_company(company).create(
            {'name': 'Project without warehouse (test)', 'company_id': company.id})
        self.assertEqual(project.sudo().location_id.location_id, root)

    def test_15_accountant_tags_a_payment_with_a_project(self):
        """An accountant without the construction groups chooses the project on a payment."""
        Project = self.env['construction.project'].with_user(self.accountant)
        self.assertIn(self.project.id, [res[0] for res in Project.name_search('Downtown')])
        with Form(self.env['account.payment'].with_user(self.accountant).with_context(
                default_payment_type='outbound', default_partner_type='supplier')) as form:
            form.partner_id = self.supplier
            form.amount = 120.0
            form.journal_id = self.company_data['default_journal_bank']
            form.construction_project_id = self.project
        payment = form.record
        payment.action_post()
        self.assertAlmostEqual(self._project().paid_total, 120)

    def test_16_costs_use_the_project_company_cost(self):
        """Product cost is company dependent (product_product.py standard_price): the material values of a
        project and the pending materials of a package use the cost in the project's company, whatever
        company the user is currently working in. Pending materials use the quantity in the product unit."""
        other = self.env['res.company'].create({'name': 'Other company (test)'})
        self.env.user.company_ids |= other
        roof = self._new_package('Roof')
        self._receive(self._po([
            (self.tile, 10, 9.0, {'construction_package_id': roof.id}),
            (self.glue, 4, 6.0, {}),
        ]))
        self.tile.with_company(other).standard_price = 100.0
        self.glue.with_company(other).standard_price = 100.0
        in_other = {'allowed_company_ids': [other.id, self.env.company.id]}
        self.env.invalidate_all()
        project = self.project.with_context(**in_other)
        self.assertAlmostEqual(project.material_on_hand, 10 * 9.0 + 4 * 6.0)
        roof = roof.with_context(**in_other)
        self.assertAlmostEqual(roof.construction_material_pending, 10 * 9.0)

    def test_17_work_package_is_named_and_found_by_its_name(self):
        """mrp.production has no display name or name search of its own (mrp_production.py): a work
        package must read as its name in the Work Package fields and be found by typing that name."""
        roof = self._new_package('Roof')
        self.assertEqual(roof.display_name, f"{roof.product_id.name} ({roof.name})")
        found = [res[0] for res in self.env['mrp.production'].with_user(self.pm).name_search('Roof')]
        self.assertIn(roof.id, found)
        self.assertIn(roof.id, [res[0] for res in self.env['mrp.production'].name_search(roof.name)])
        plain = self.env['mrp.production'].create({'product_id': self.glue.id, 'product_qty': 1})
        self.assertEqual(plain.display_name, plain.name, "Other manufacturing orders are not changed")
        self.assertNotIn(plain.id, [res[0] for res in self.env['mrp.production'].name_search('Glue')])

    def test_18_list_wizards_open_wide_and_package_has_finish(self):
        """Wizards with line lists open as extra-large dialogs (web action_service.js dialog_size) and the
        work package form has the Finish button next to Add Material / Add Service."""
        roof = self._new_package('Roof')
        self._po([(self.labour, 1, 100.0, {'construction_package_id': roof.id})], partner=self.contractor)
        order = self.project.purchase_ids
        for action in (self.project.action_new_purchase(), self.project.action_receive(),
                       order.action_construction_receive(), roof.action_construction_add_material(),
                       roof.action_construction_add_service(), roof.action_construction_finish()):
            self.assertEqual(action['context'].get('dialog_size'), 'extra-large', action['res_model'])
        arch = self.env['mrp.production'].get_views([(False, 'form')])['views']['form']['arch']
        self.assertIn('action_construction_finish', arch)

    def test_19_group_rows_do_not_add_up_balances_or_mixed_units(self):
        """A running balance and quantities in different units (days, hours, units) have no meaningful
        total: list group rows must not show one."""
        ledger = self.env['construction.vendor.ledger'].fields_get(['balance', 'paid'], ['aggregator'])
        self.assertFalse(ledger['balance'].get('aggregator'))
        self.assertEqual(ledger['paid'].get('aggregator'), 'sum')
        report = self.env['construction.service.report'].fields_get(['qty_ordered', 'qty_done'], ['aggregator'])
        self.assertFalse(report['qty_ordered'].get('aggregator'))
        self.assertFalse(report['qty_done'].get('aggregator'))

    def test_30_receive_locked_purchase_order(self):
        """Odoo 18: with “Lock Confirmed Orders” (po_lock) a confirmed order goes straight to the
        Locked ('done') state (purchase_order.py button_approve). It must still be received from the
        project: goods and services."""
        self.env.company.po_lock = 'lock'
        order = self._po([
            (self.tile, 10, 9.0, {}),
            (self.labour, 1, 500.0, {'construction_category_id': self.c_construction.id}),
        ])
        self.assertEqual(order.state, 'done')
        lines = self.env['construction.receive.wizard']._pending_lines(self.project)
        self.assertEqual(lines, order.order_line)
        receive = self.env['construction.receive.wizard'].with_user(self.pm).with_context(
            default_project_id=self.project.id).create({})
        receive.action_fill_all()
        receive.action_receive()
        self.assertEqual(order.order_line.mapped('qty_received'), [10, 1])
        project = self._project()
        self.assertAlmostEqual(project.material_received, 90)
        self.assertAlmostEqual(project.received_total, 590)
