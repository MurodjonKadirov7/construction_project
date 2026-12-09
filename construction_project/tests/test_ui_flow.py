"""Construction project - tested like in the browser: every window through Form (saved like the web
client), with the rights of an ordinary project user and of an administrator. Every button and every
menu is opened."""
from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged

from .common import ConstructionCommon


@tagged('post_install', '-at_install', 'construction_ui')
class TestConstructionUI(ConstructionCommon):

    # ------------------------------------------------------------------
    # Veb-mijozga o'xshash yordamchilar
    # ------------------------------------------------------------------
    def _spec(self, model, view_type, view_id=False):
        """web_read specification for the fields of the view."""
        views = model.get_views([(view_id, view_type)])
        arch = etree.fromstring(views['views'][view_type]['arch'])
        fields = model._fields
        spec = {}
        for node in arch.iter('field'):
            name = node.get('name')
            if name not in fields or name in spec:
                continue
            field = fields[name]
            if field.type in ('many2one', 'one2many', 'many2many'):
                spec[name] = {'fields': {'display_name': {}}}
            else:
                spec[name] = {}
        return spec

    def _run_action(self, user, action, label):
        """Open the result of an action like the web client: load the views and read the records."""
        if not action or action is True or action.get('type') != 'ir.actions.act_window':
            return action
        ctx = dict(action.get('context') or {}) if isinstance(action.get('context'), dict) else {}
        model = self.env[action['res_model']].with_user(user).with_context(ctx)
        res_id = action.get('res_id')
        try:
            if res_id:
                view_id = next((v for v, t in action.get('views') or [] if t == 'form'), False)
                model.browse(res_id).web_read(self._spec(model, 'form', view_id))
            else:
                modes = (action.get('view_mode') or 'list').split(',')
                view_type = 'list' if 'list' in modes else modes[0]
                if view_type not in ('list', 'kanban', 'form'):
                    return action
                domain = action.get('domain') or []
                if isinstance(domain, str):
                    domain = []
                model.web_search_read(domain, self._spec(model, view_type), limit=80)
        except Exception as e:
            raise AssertionError(f"{label}: error when {user.login} opens it - {type(e).__name__}: {e}") from e
        return action

    def _form_wizard(self, user, action, view=None):
        model = self.env[action['res_model']].with_user(user).with_context(action.get('context') or {})
        return Form(model, view=view)

    # ------------------------------------------------------------------
    # 1. Asosiy oqim - loyiha rahbari
    # ------------------------------------------------------------------
    def test_20_full_flow_like_browser(self):
        pm = self.pm
        # Loyiha kartasi
        with Form(self.env['construction.project'].with_user(pm)) as f:
            f.name = 'Uptown branch (UI)'
            f.code = 'UP-UI'
            with f.budget_line_ids.new() as b:
                b.category_id = self.c_construction
                b.amount = 5_000
            with f.budget_line_ids.new() as b:
                b.category_id = self.c_equipment
                b.amount = 2_000
        project = f.record
        self.assertEqual(len(project.budget_line_ids), 2)

        # Ish paketlari
        def new_package(name):
            wf = self._form_wizard(pm, project.action_new_package())
            wf.name = name
            wf.category_id = self.c_construction
            res = wf.save().action_create()
            return self.env['mrp.production'].browse(res['res_id'])
        roof, floor = new_package('Roof'), new_package('Floor')

        # Xarid - loyiha ichidan
        wf = self._form_wizard(pm, project.action_new_purchase())
        wf.partner_id = self.supplier
        for product, qty, price, package, category in [
                (self.tile, 100, 9.0, roof, None), (self.glue, 20, 6.0, None, None),
                (self.shelf, 2, 250.0, None, self.c_equipment)]:
            with wf.line_ids.new() as line:
                line.product_id = product
                line.quantity = qty
                line.price_unit = price
                if package:
                    line.package_id = package
                if category:
                    line.category_id = category
        wf.save().action_confirm()
        order = project.purchase_ids
        self.assertEqual(order.state, 'purchase')

        wf = self._form_wizard(pm, project.action_new_purchase())
        wf.partner_id = self.contractor
        with wf.line_ids.new() as line:
            line.product_id = self.labour
            line.quantity = 1
            line.price_unit = 1_000
            line.category_id = self.c_construction
        wf.save().action_confirm()
        labour_order = project.purchase_ids - order
        self.assertEqual(labour_order.state, 'purchase')

        # Qisman qabul (loyiha tugmasi)
        rf = self._form_wizard(pm, project.action_receive(), 'construction_project.construction_receive_wizard_view_form')
        for i in range(len(rf.line_ids)):
            with rf.line_ids.edit(i) as line:
                line.qty_now = {self.tile: 60, self.glue: 20, self.shelf: 2}.get(line.product_id, 0)
        rf.save().action_receive()
        tile_line = order.order_line.filtered(lambda l: l.product_id == self.tile)
        self.assertEqual(tile_line.qty_received, 60)
        self.assertEqual(sum(roof.move_raw_ids.mapped('product_uom_qty')), 60)

        # Qolgani - PO qatoridagi “Receive” va “Everything Arrived”
        rf = self._form_wizard(pm, order.with_user(pm).action_construction_receive(),
                               'construction_project.construction_receive_wizard_view_form')
        wizard = rf.save()
        wizard.action_fill_all()
        wizard.action_receive()
        self.assertEqual(tile_line.qty_received, 100)

        # Xizmat: yarmi bajarildi
        rf = self._form_wizard(pm, labour_order.with_user(pm).action_construction_receive(),
                               'construction_project.construction_receive_wizard_view_form')
        with rf.line_ids.edit(0) as line:
            line.qty_now = 0.5
        rf.save().action_receive()
        self.assertEqual(labour_order.order_line.qty_received, 0.5)

        # Roof'ga bo'sh xizmatdan 40%
        sf = self._form_wizard(pm, roof.with_user(pm).action_construction_add_service(),
                               'construction_project.construction_package_service_wizard_view_form')
        with sf.line_ids.edit(0) as line:
            line.percent = 40
        sf.save().action_add()
        self.assertAlmostEqual(labour_order.order_line.construction_free_percent, 60)

        # Floor'ga xarid qatoridan 30% (qatordagi “split” oynasi)
        split = labour_order.order_line.with_user(pm).action_construction_split()
        with Form(self.env['purchase.order.line'].with_user(pm).browse(split['res_id']),
                  view='construction_project.purchase_order_line_form_construction_split') as spf:
            with spf.construction_share_ids.new() as share:
                share.package_id = floor
                share.percent = 30
        self.assertAlmostEqual(labour_order.order_line.construction_free_percent, 30)

        # Floor'ga lokatsiyadan yelim
        mf = self._form_wizard(pm, floor.with_user(pm).action_construction_add_material(),
                               'construction_project.construction_package_material_wizard_view_form')
        with mf.line_ids.edit(0) as line:
            self.assertEqual(line.available, 20)
            line.quantity = 15
        mf.save().action_add()
        self.assertEqual(sum(floor.move_raw_ids.mapped('product_uom_qty')), 15)

        # Paketlarni yakunlash: Roof - 90 m² ishlatildi, 10 qoldi
        ff = self._form_wizard(pm, roof.with_user(pm).action_construction_finish(),
                               'construction_project.construction_package_finish_wizard_view_form')
        with ff.line_ids.edit(0) as line:
            line.consumed = 90
        ff.save().action_finish()
        self.assertEqual(roof.state, 'done')
        ff = self._form_wizard(pm, floor.with_user(pm).action_construction_finish(),
                               'construction_project.construction_package_finish_wizard_view_form')
        ff.save().action_finish()
        self.assertEqual(floor.state, 'done')

        # To'lovlar: buxgalter - naqd (formadan) va bank
        with Form(self.env['account.payment'].with_user(self.accountant).with_context(
                default_payment_type='outbound', default_partner_type='supplier')) as pf:
            pf.partner_id = self.supplier
            pf.amount = 500
            pf.journal_id = self.company_data['default_journal_cash']
            pf.construction_project_id = project
            pf.construction_purchase_id = order
        pf.record.action_post()
        self._payment(self.contractor, 300.0, construction_project_id=project.id,
                      construction_purchase_id=labour_order.id)

        # Raqamlar
        self.env.invalidate_all()
        project = project.with_user(pm)
        self.assertAlmostEqual(roof.construction_total_cost, 90 * 9 + 200)       # 810 + 1000*0.5*40%
        self.assertAlmostEqual(floor.construction_total_cost, 15 * 6 + 150)      # 90 + 1000*0.5*30%
        self.assertAlmostEqual(project.direct_cost, 500 + 150)                   # stellaj + bo'sh 30% xizmat
        self.assertAlmostEqual(project.actual_total, 1_010 + 240 + 650)
        self.assertAlmostEqual(project.material_on_hand, 10 * 9 + 5 * 6)
        self.assertAlmostEqual(project.paid_total, 800)
        self.assertEqual(project.payment_count, 2)

        # Loyiha kartasini rahbar ochadi (barcha tablar, hisoblangan maydonlar)
        self._run_action(pm, project.get_formview_action(), 'Project form')
        # Kartadagi har bir tugma va raqam
        for method in ['action_open_purchases', 'action_open_productions', 'action_open_payments',
                       'action_open_materials', 'action_open_ledger', 'action_open_budget_report',
                       'action_open_packages_done', 'action_open_packages_wip', 'action_open_direct_costs',
                       'action_open_ordered', 'action_open_received', 'action_open_material_moves',
                       'action_open_material_used', 'action_print_statement']:
            self._run_action(pm, getattr(project, method)(), method)
        self.assertEqual(len(self.env['construction.vendor.ledger'].search(
            project.action_open_payments()['domain'])), 2, "The Payments button shows only payments")

        # Tablardagi “ochish” tugmalari
        for po in project.purchase_ids:
            self._run_action(pm, po.with_user(pm).get_formview_action(), 'Purchases tab')
        for mo in project.production_ids:
            self._run_action(pm, mo.with_user(pm).get_formview_action(), 'Work packages tab')
        for row in project.service_report_ids:
            self._run_action(pm, row.with_user(pm).action_open_purchase(), 'Service -> purchase')
            if row.package_id:
                self._run_action(pm, row.with_user(pm).action_open_package(), 'Service -> package')
        for quant in project.material_quant_ids:
            self._run_action(pm, quant.with_user(pm).action_construction_history(), 'Material history')
        for line in project.budget_line_ids:
            self._run_action(pm, line.with_user(pm).action_open_direct_costs(), 'Budget -> services')
            self._run_action(pm, line.with_user(pm).action_open_package_costs(), 'Budget -> packages')
        self.env.flush_all()
        for row in self.env['construction.vendor.ledger'].with_user(pm).search([('project_id', '=', project.id)]):
            if row.doc_type == 'payment':
                with self.assertRaises(UserError, msg="A payment needs accounting rights"):
                    row.action_open_document()
                self._run_action(self.manager, row.with_user(self.manager).action_open_document(),
                                 'Ledger -> payment')
                continue
            self._run_action(pm, row.action_open_document(), f'Ledger -> {row.doc_type}')
        for row in self.env['construction.budget.report'].with_user(pm).search([('project_id', '=', project.id)]):
            self._run_action(pm, row.action_open_direct_costs(), 'Budget report -> services')
            self._run_action(pm, row.action_open_package_costs(), 'Budget report -> packages')
        for mo in project.production_ids:
            for line in mo.construction_purchase_line_ids:
                self._run_action(pm, line.with_user(pm).action_construction_open_order(), 'MO -> purchase')
            for share in mo.construction_share_ids:
                self._run_action(pm, share.with_user(pm).action_open_order(), 'MO share -> purchase')

        # Reconciliation statement - chop etish
        stf = self._form_wizard(pm, project.action_print_statement())
        stf.partner_id = self.supplier
        report_action = stf.save().action_print()
        html, __ = self.env['ir.actions.report'].with_user(pm)._render_qweb_html(
            report_action['report_name'], report_action['context'].get('active_ids') or stf.record.ids,
            data=report_action.get('data'))
        self.assertIn(b'Reconciliation Statement', html)

        # Yopish: rahbar yopa olmaydi; administrator - qoldiq material to'sqinlik qiladi
        with self.assertRaises(AccessError):
            project.action_open_close_wizard()
        with self.assertRaises(AccessError):
            project.action_cancel()
        manager_project = project.with_user(self.manager)
        cf = self._form_wizard(self.manager, manager_project.action_open_close_wizard())
        self.assertTrue(cf.has_blockers, "10 m² of tile and 5 bags of glue are in the location")

    # ------------------------------------------------------------------
    # 2. Har bir menyu - rahbar va administrator
    # ------------------------------------------------------------------
    def test_21_every_menu_opens(self):
        root = self.env.ref('construction_project.menu_construction_root')
        for user in (self.pm, self.manager):
            Menu = self.env['ir.ui.menu'].with_user(user)
            visible = Menu.browse(Menu._visible_menu_ids())
            menus = visible.filtered(lambda m: m.action and m.parent_path.startswith(root.parent_path))
            self.assertTrue(menus)
            for menu in menus:
                action = self.env[menu.action._name].with_user(user).browse(menu.action.id)
                xmlid = action.get_external_id().get(action.id)
                data = self.env['ir.actions.act_window'].with_user(user)._for_xml_id(xmlid) \
                    if xmlid else action.read()[0]
                if isinstance(data.get('context'), str):
                    data['context'] = {}
                self._run_action(user, data, f'Menu “{menu.complete_name}”')
            if user == self.pm:
                self.assertFalse(menus.filtered(
                    lambda m: m == self.env.ref('construction_project.menu_construction_config')),
                    "Configuration is for administrators only")

    # ------------------------------------------------------------------
    # 3. Chekka holatlar
    # ------------------------------------------------------------------
    def test_22_return_cancel_late_reopen(self):
        pm = self.pm
        project = self.project.with_user(pm)
        roof = self._new_package('Roof')
        order = self._po([(self.tile, 50, 9.0, {'construction_package_id': roof.id})])
        late = self._po([(self.tile, 5, 9.0, {'construction_package_id': roof.id})])   # keyinroq keladi
        pending = self._po([(self.glue, 10, 6.0, {})])                                   # bekor qilinadi
        self._receive(order)

        # Sotuvchiga 10 m² qaytarish (standart qaytarish oynasi)
        picking = order.picking_ids.filtered(lambda p: p.state == 'done')
        rf = Form(self.env['stock.return.picking'].with_user(pm).with_context(
            active_id=picking.id, active_ids=picking.ids, active_model='stock.picking'))
        with rf.product_return_moves.edit(0) as line:
            line.quantity = 10
        res = rf.save().action_create_returns()
        ret = self.env['stock.picking'].browse(res['res_id'])
        ret.move_ids.quantity = 10
        ret.move_ids.picked = True
        ret.button_validate()
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(order.order_line.qty_received, 40)
        rows = self.env['construction.vendor.ledger'].search(
            [('project_id', '=', project.id), ('doc_type', '=', 'return')])
        self.assertAlmostEqual(sum(rows.mapped('received')), -90)
        self.assertAlmostEqual(project.material_received, 360)

        # Paket: komponentda 50, lokatsiyada 40 - yakunlashda 40 dan ko'p sarf qilib bo'lmaydi
        ff = self._form_wizard(pm, roof.with_user(pm).action_construction_finish(),
                               'construction_project.construction_package_finish_wizard_view_form')
        with ff.line_ids.edit(0) as line:
            self.assertEqual(line.available, 40)
            line.consumed = 45
        wizard = ff.save()
        with self.assertRaises(UserError):
            wizard.action_finish()
        wizard.line_ids.consumed = 40
        wizard.action_finish()
        self.assertEqual(roof.state, 'done')

        # Bekor qilingan buyurtma qabulda ko'rinmaydi
        pending.with_user(pm).button_cancel()
        self.assertNotIn(pending.order_line, self.env['construction.receive.wizard']._pending_lines(self.project))

        # Yopilgan paketga kech kelgan material lokatsiyada qoladi, paket tannarxi o'zgarmaydi
        cost = roof.construction_total_cost
        self._receive(late)
        self.env.invalidate_all()
        self.assertEqual(roof.state, 'done')
        self.assertAlmostEqual(roof.construction_total_cost, cost)
        self.assertAlmostEqual(project.material_on_hand, 45)

        # Yopish -> qayta ochish (administrator)
        scrap = self.env['stock.scrap'].create({
            'product_id': self.tile.id, 'scrap_qty': 5,
            'location_id': self.project.sudo().material_location_id.id})
        scrap.action_validate()
        cf = self._form_wizard(self.manager, self.project.with_user(self.manager).action_open_close_wizard())
        self.assertFalse(cf.has_blockers)
        if cf.has_warnings:
            cf.confirm_warnings = True
        cf.save().action_close()
        self.assertEqual(self.project.state, 'done')
        with self.assertRaises(UserError):
            project.action_new_purchase()
        self.project.with_user(self.manager).action_reopen()
        self.assertEqual(self.project.state, 'progress')

    # ------------------------------------------------------------------
    # 4. Boshqa valyutadagi xarid
    # ------------------------------------------------------------------
    def test_23_foreign_currency_purchase(self):
        """Purchase in another currency (1 company currency = 2 foreign): the vendor ledger, services and
        cost must be in company currency."""
        foreign = self.setup_other_currency('EUR', rates=[('2000-01-01', 2.0)])
        order = self.env['purchase.order'].with_user(self.pm).create({
            'partner_id': self.supplier.id, 'construction_project_id': self.project.id, 'currency_id': foreign.id,
            'order_line': [
                Command.create({'product_id': self.tile.id, 'product_qty': 10, 'price_unit': 20.0}),
                Command.create({'product_id': self.banner.id, 'product_qty': 1, 'price_unit': 400.0}),
            ]})
        order.button_confirm()
        self._receive(order)
        order.order_line.filtered(lambda l: l.product_id == self.banner).qty_received = 1
        self.env.flush_all()
        self.env.invalidate_all()
        project = self._project()
        # 10 x 20 EUR = 200 EUR = 100 kompaniya valyutasida; banner 400 EUR = 200
        self.assertAlmostEqual(project.material_received, 100)
        self.assertAlmostEqual(project.received_total, 300, msg="Vendor ledger in company currency")
        self.assertAlmostEqual(project.direct_cost, 200, msg="Service cost in company currency")
        rows = self.env['construction.service.report'].search([('project_id', '=', project.id)])
        self.assertAlmostEqual(sum(rows.mapped('done_amount')), 200, msg="Service status in company currency")
        self.assertAlmostEqual(project.ordered_total, 300, msg="Ordered - in company currency")
        self.assertAlmostEqual(order.construction_received_percent, 100)
        self._cash_payment(self.supplier, 120.0, construction_project_id=self.project.id,
                           construction_purchase_id=order.id)
        project = self._project()
        self.assertAlmostEqual(project.debt_total, 180, msg="We owe = 300 received - 120 paid")
        self.assertAlmostEqual(order.construction_paid_amount, 120)
