from collections import defaultdict

from odoo import fields, models


class ConstructionStatementWizard(models.TransientModel):
    """Reconciliation statement: one or all vendors of a project, for printing."""

    _name = "construction.statement.wizard"
    _description = "Reconciliation Statement"

    project_id = fields.Many2one("construction.project", "Project", required=True)
    partner_id = fields.Many2one(
        "res.partner", "Vendor", help="Leave empty for all vendors."
    )
    date_from = fields.Date("From")
    date_to = fields.Date("To")
    currency_id = fields.Many2one(related="project_id.currency_id")

    def _rows_by_partner(self):
        """Return ``[(vendor, opening balance, rows, total paid, total received, closing balance)]``."""
        self.ensure_one()
        domain = [("project_id", "=", self.project_id.id)]
        if self.partner_id:
            domain.append(("partner_id", "=", self.partner_id.id))
        if self.date_to:
            domain.append(("date", "<=", self.date_to))
        grouped = defaultdict(list)
        for row in self.env["construction.vendor.ledger"].search(
            domain, order="partner_id, date, id"
        ):
            grouped[row.partner_id].append(row)
        result = []
        for partner, rows in sorted(
            grouped.items(), key=lambda item: item[0].display_name or ""
        ):
            opening = sum(
                r.received - r.paid
                for r in rows
                if self.date_from and r.date < self.date_from
            )
            period = [r for r in rows if not self.date_from or r.date >= self.date_from]
            paid = sum(r.paid for r in period)
            received = sum(r.received for r in period)
            result.append(
                (partner, opening, period, paid, received, opening + received - paid)
            )
        return result

    def action_print(self):
        self.ensure_one()
        return self.env.ref(
            "construction_project.action_report_construction_statement"
        ).report_action(self)

    def action_open(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "construction_project.construction_vendor_ledger_action"
        )
        domain = [("project_id", "=", self.project_id.id)]
        if self.partner_id:
            domain.append(("partner_id", "=", self.partner_id.id))
        action["domain"] = domain
        action["context"] = {"search_default_group_partner": 1}
        return action
