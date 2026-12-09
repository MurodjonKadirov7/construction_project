from markupsafe import Markup
from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount


class ConstructionProjectCloseWizard(models.TransientModel):
    _name = "construction.project.close.wizard"
    _description = "Close a Construction Project"

    project_id = fields.Many2one(
        "construction.project", "Project", required=True, readonly=True
    )
    currency_id = fields.Many2one(related="project_id.currency_id")
    date_closed = fields.Date(
        "Closing Date", required=True, default=fields.Date.context_today
    )
    budget_total = fields.Monetary(related="project_id.budget_total")
    actual_total = fields.Monetary(related="project_id.actual_total")
    material_on_hand = fields.Monetary(related="project_id.material_on_hand")
    debt_total = fields.Monetary(related="project_id.debt_total")
    advance_total = fields.Monetary(related="project_id.advance_total")
    blockers = fields.Html(
        "Blocking the Closing", compute="_compute_checks", sanitize=False
    )
    has_blockers = fields.Boolean(compute="_compute_checks")
    warnings = fields.Html("Warnings", compute="_compute_checks", sanitize=False)
    has_warnings = fields.Boolean(compute="_compute_checks")
    confirm_warnings = fields.Boolean("I have seen the warnings, close anyway")

    def _check_lists(self):
        """Return ``(blockers, warnings)`` as lists of texts."""
        self.ensure_one()
        project = self.project_id.sudo()
        blockers, warnings = [], []
        if not project:
            return blockers, warnings
        currency = project.currency_id
        open_productions = project.production_ids.filtered(
            lambda p: p.state not in ("done", "cancel")
        )
        if open_productions:
            blockers.append(
                self.env._(
                    "Unfinished work packages: %s.",
                    ", ".join(open_productions.mapped("display_name")),
                )
            )
        open_orders = project.purchase_ids.filtered(
            lambda o: o.state in ("draft", "sent", "to approve")
        )
        if open_orders:
            blockers.append(
                self.env._(
                    "Purchase orders not confirmed: %s.",
                    ", ".join(open_orders.mapped("name")),
                )
            )
        open_payments = project.payment_ids.filtered(
            lambda p: p.state == "draft"
        ).mapped("display_name")
        if open_payments:
            blockers.append(
                self.env._("Payments not posted: %s.", ", ".join(open_payments))
            )
        if project._has_material_on_hand():
            blockers.append(
                self.env._(
                    "Unused material is left in the project location (%s). Move it to another project or to the "
                    "main stock, or scrap it.",
                    format_amount(self.env, project.material_on_hand, currency),
                )
            )
        if not currency.is_zero(project.debt_total):
            warnings.append(
                self.env._(
                    "Vendors are not fully paid: %s.",
                    format_amount(self.env, project.debt_total, currency),
                )
            )
        if not currency.is_zero(project.advance_total):
            warnings.append(
                self.env._(
                    "Advances paid to vendors are not settled: %s.",
                    format_amount(self.env, project.advance_total, currency),
                )
            )
        if project.budget_total and project.actual_total > project.budget_total:
            warnings.append(
                self.env._(
                    "The budget is exceeded by %s.",
                    format_amount(
                        self.env, project.actual_total - project.budget_total, currency
                    ),
                )
            )
        return blockers, warnings

    @staticmethod
    def _html_list(items):
        return (
            Markup('<ul class="mb-0">%s</ul>')
            % Markup().join(Markup("<li>%s</li>") % item for item in items)
            if items
            else False
        )

    @api.depends("project_id")
    def _compute_checks(self):
        for wiz in self:
            blockers, warnings = wiz._check_lists()
            wiz.has_blockers = bool(blockers)
            wiz.blockers = self._html_list(blockers)
            wiz.has_warnings = bool(warnings)
            wiz.warnings = self._html_list(warnings)

    def action_close(self):
        self.ensure_one()
        project = self.project_id
        project._check_manager()
        if project.state not in ("draft", "progress"):
            raise UserError(self.env._("The project is already closed or cancelled."))
        blockers, warnings = self._check_lists()
        if blockers:
            raise UserError(
                self.env._(
                    "The project cannot be closed yet:\n- %s", "\n- ".join(blockers)
                )
            )
        if warnings and not self.confirm_warnings:
            raise UserError(
                self.env._(
                    "Review the warnings and tick “I have seen the warnings, close anyway”."
                )
            )
        project.write({"state": "done", "date_closed": self.date_closed})
        project.message_post(
            body=Markup(self.env._("Project closed. Actual cost: <b>%s</b>."))
            % format_amount(self.env, project.actual_total, project.currency_id)
        )
        return {"type": "ir.actions.act_window_close"}
