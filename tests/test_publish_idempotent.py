"""publish() is idempotent: on a real table, a second pass changes no field of any row; and where the table already
stores the public vocabulary (it ships provenance_refs.csv), the first pass leaves every stored cell as it is."""
import copy
import csv
import os
import unittest

from engine.emit import carry
from engine.public import publish
from tests.test_api_support import real_table


class RealRows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        table, why = real_table()
        if table is None:
            raise unittest.SkipTest(why)
        cls.table = table
        with open(os.path.join(table, "pairs.csv"), encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            cls.columns = reader.fieldnames
            cls.rows = list(reader)

    def records(self):
        """Every row twice: as the API emits it (carry), and with every column at the top of the record."""
        for row in self.rows:
            key = {"mol_a": int(row["mol_a"]), "mol_b": int(row["mol_b"])}
            yield row, carry(dict(key, grade=row["grade"], grade_basis=row["grade_basis"]), self.columns, row)
            yield row, dict(row, **key)

    def differences(self, before, after):
        out = [k for k in set(before) | set(after) if k != "table_fields" and before.get(k) != after.get(k)]
        a, b = before.get("table_fields") or {}, after.get("table_fields") or {}
        return out + ["table_fields." + k for k in set(a) | set(b) if a.get(k) != b.get(k)]

    def test_second_pass_changes_no_field(self):
        n, bad = 0, []
        for _row, rec in self.records():
            once = publish(rec)
            kept = copy.deepcopy(once)
            n += 1
            diff = self.differences(kept, publish(once))
            if diff:
                bad.append((rec["mol_a"], rec["mol_b"], diff))
        self.assertEqual(n, 2 * len(self.rows))
        self.assertGreater(n, 0)
        self.assertEqual(len(bad), 0, bad[:5])

    def test_stored_public_cells_pass_through(self):
        if not os.path.exists(os.path.join(self.table, "provenance_refs.csv")):
            self.skipTest("this table stores the internal spelling")
        bad = {}
        for _row, rec in self.records():
            out = publish(rec)
            for k in self.differences(rec, out):
                # the one field publish adds
                if k.endswith("grade_basis_ref") and out.get("grade_basis_ref") is None \
                        and (out.get("table_fields") or {}).get("grade_basis_ref") is None:
                    continue
                bad.setdefault(k, []).append((rec["mol_a"], rec["mol_b"]))
        self.assertEqual({k: len(v) for k, v in bad.items()}, {}, {k: v[:3] for k, v in bad.items()})


if __name__ == "__main__":
    unittest.main()
