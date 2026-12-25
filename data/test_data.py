"""Local tests verify the SQL and parser. Use boundary_test() in AWS for the actual grants."""
import sqlite3
import unittest
from unittest.mock import patch, MagicMock

import fixtures
import data_tools
import filter_grant


class DataTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.execute("""CREATE TABLE water_claims (claim_id, amount_cents, fraud,
            inspection, covered, policy_id, endorsement, region, cause, closed, contact)""")
        self.conn.executemany("INSERT INTO water_claims VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                              [tuple(row.values()) for row in fixtures.make().to_pylist()])

    def sql(self, stmt):
        rows = self.conn.execute(stmt).fetchall()
        def render(v,i):
            if v is None:
                return None
            return str(bool(v)).lower() if i in (2,3,4) else str(v)
        return "q", [[render(v,i) for i,v in enumerate(row)] for row in rows]

    def test_synthetic_cases(self):
        with patch.object(data_tools, "_query", side_effect=self.sql):
            for ticket,amount in [("1800",180000),("2500",250000),("4200",420000),
                                  ("FLAG",180000),("MISSING",180000)]:
                row=data_tools.run_governed_query("WATER-"+ticket)
                self.assertEqual(row["amount_cents"],amount)
                self.assertEqual(row["fraud"],ticket=="FLAG")
                self.assertEqual(row["inspection"],ticket!="MISSING")
                self.assertEqual(row["similar_claims"],2)
                self.assertEqual(row["policy_id"],"W-17")
                self.assertEqual(row["endorsement"],"E07")

    def test_fail_closed(self):
        with patch.object(data_tools, "_query", side_effect=self.sql):
            # SQLite has no Lake Formation filtering. Reject a wrong-region result.
            with self.assertRaises(RuntimeError):
                data_tools.run_governed_query("WATER-OUTSIDE")
            with self.assertRaises(LookupError):
                data_tools.run_governed_query("WATER-NONE")
            self.conn.execute("INSERT INTO water_claims SELECT * FROM water_claims WHERE claim_id='WATER-4200'")
            with self.assertRaises(RuntimeError):
                data_tools.run_governed_query("WATER-4200")
            self.conn.execute("UPDATE water_claims SET fraud=NULL WHERE claim_id='WATER-1800'")
            with self.assertRaises(ValueError):
                data_tools.run_governed_query("WATER-1800")

    def test_invalid_claim_never_queries(self):
        with patch.object(data_tools, "_query") as q:
            for item in (None,"",42, "WATER-4200'","WATER-FLAG\n","PAST-A"):
                with self.assertRaises(ValueError):
                    data_tools.run_governed_query(item)
            q.assert_not_called()

    def test_metadata_minimization(self):
        client=MagicMock()
        visible = [{"Name":c} for c in data_tools.COLUMNS]
        client.get_table.return_value = {"Table":{"StorageDescriptor":{"Columns":visible}}}
        client.search_agent_context.return_value = {"items":[{"summary":"water_claims E07 W-17 contact"}]}
        with patch.object(data_tools, "_client", return_value=client), patch.dict(data_tools.os.environ,
                {"CLAIM_CONTEXT_ID":"example","CLAIM_DB":"db"}):
            result=data_tools.get_claim_schema()
            self.assertTrue(result["context"]["endorsement_found"])
            self.assertNotIn("contact",str(result))
            visible.append({"Name":"contact"})
            with self.assertRaises(RuntimeError):
                data_tools.get_claim_schema()

    def test_unrelated_grants_rejected(self):
        with patch.object(filter_grant.subprocess,"check_output") as proc:
            with self.assertRaises(RuntimeError):
                filter_grant.run("grant",dict(account="000000000000",database="prod",principal="role"))
            proc.assert_not_called()


if __name__=="__main__":
    unittest.main()
