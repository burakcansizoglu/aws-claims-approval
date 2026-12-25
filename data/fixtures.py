"""Generate eight synthetic records for the governed table. Run before Terraform."""
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq

def make():
    samples = [
        ("WATER-1800", 180000), ("WATER-2500", 250000), ("WATER-4200", 420000),
        ("WATER-FLAG", 180000), ("WATER-MISSING", 180000),
        ("WATER-OUTSIDE", 640000), ("PAST-A", 197000), ("PAST-B", 321000)
    ]
    rows = []
    for i, (ticket, cents) in enumerate(samples):
        rows.append(dict(claim_id=ticket, amount_cents=cents, fraud=ticket=="WATER-FLAG",
                         inspection=ticket!="WATER-MISSING", covered=True,
                         policy_id="W-17", endorsement="E07",
                         region="US" if ticket=="WATER-OUTSIDE" else "EU",
                         cause="burst pipe", closed=ticket.startswith("PAST"),
                         contact=f"synthetic-{i}@example.invalid"))
    return pa.Table.from_pylist(rows)

if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / ".private" / "water.parquet"
    path.parent.mkdir(exist_ok=True, mode=0o700)
    pq.write_table(make(), path)
    assert pq.read_table(path).equals(make())
    print("Eight synthetic rows written, including one out-of-region row and two closed cases.")
