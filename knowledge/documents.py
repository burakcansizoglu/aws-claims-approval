"""Generate one short policy and four synthetic reports. No customer data."""
from pathlib import Path
from reportlab.lib.colors import HexColor
from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

DEST = Path(__file__).resolve().parent / "output" / "pdf"
INK, BLUE, TEAL, MUTED = "#12213d", "#293f9b", "#08726b", "#415672"

POLICY = [
    ("01", "Resulting damage",
     "W-17 covers resulting water damage from a sudden burst pipe when endorsement E07 is active. The cost of replacing the failed pipe is excluded."),
    ("02", "Required evidence",
     "Match the inspection report to the claim. Confirm the endorsement was active on the loss date in the policy register. If the report is missing or a fraud flag is open, hold the case for investigation."),
    ("03", "Authority limit",
     "A verified loss of up to USD 2,500 may use the automatic route. A larger loss requires a manager to approve the exact claim and amount. A manager cannot waive the evidence checks."),
]
REPORTS = {
    "WATER-1800": ("Kitchen", "Water reached the cabinet bases. Drying and base panel replacement are required."),
    "WATER-2500": ("Hallway", "The wet plaster and skirting need drying and replacement at the base of the wall."),
    "WATER-4200": ("Living room", "Water spread beneath the floorboards. Remove wet boards, dry the subfloor and reinstate the flooring."),
    "WATER-FLAG": ("Utility room", "Water damaged the wall lining. The estimate needs a separate review of supporting records."),
}


def render(doc, sections, policy=False):
    pdf = Canvas(str(DEST / (doc + ".pdf")), pagesize=(600, 750), invariant=1)
    pdf.setAuthor("Nextrazen")
    title = "Water damage cover" if policy else "Inspection report"
    pdf.setTitle(f"{doc} | {title} | Nextrazen synthetic lab")
    accent = BLUE if policy else TEAL

    def text(x, y, value, size=13, bold=False, color=INK):
        font = "Helvetica-Bold" if bold else "Helvetica"
        assert pdf.stringWidth(value, font, size) <= 556 - x
        pdf.setFillColor(HexColor(color))
        pdf.setFont(font, size)
        pdf.drawString(x, y, value)

    def bar(y, height, color):
        pdf.setFillColor(HexColor(color))
        pdf.rect(44, y, 512, height, stroke=0, fill=1)

    bar(708, 5, accent)
    text(44, 674, "NEXTRAZEN    /    CLAIMS LAB", 11, True, accent)
    text(436, 674, "SYNTHETIC FILE", 11, True, MUTED)
    text(44, 606, title, 34, True)
    text(44, 571, ("Policy " if policy else "Claim ") + doc + "   /   Revision 1", 15, False, accent)
    bar(544, 1, "#d2dbe5")
    for pos, (number, heading, body) in enumerate(sections):
        y = 503 - 132 * pos
        text(44, y, number, 13, True, accent)
        text(87, y, heading, 17, True)
        lines = simpleSplit(body, "Helvetica", 13, 468)
        assert len(lines) <= 4
        for line_num, line in enumerate(lines):
            text(87, y - 28 - line_num * 19, line, 13, False, MUTED)
    bar(86, 1, "#d2dbe5")
    text(44, 57, "Training example only. No real insurance or payment authority.", 11, False, MUTED)
    text(514, 57, "1 / 1", 11, True, accent)
    pdf.showPage()
    pdf.save()


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    render("W-17", POLICY, True)
    for claim, (room, damage) in REPORTS.items():
        render(claim, [
            ("01", "Origin of loss", f"Inspection for {claim} confirms a sudden burst pipe. The supply was isolated during the visit."),
            ("02", room, damage),
            ("03", "Scope of repair", "The repair scope covers resulting water damage only. Pipe replacement is priced separately. Check the current claim register for the verified amount and any holds."),
        ])
    print(f"Generated {len(REPORTS) + 1} synthetic PDFs in {DEST}")
