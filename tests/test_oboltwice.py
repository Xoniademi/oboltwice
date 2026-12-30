import itertools
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import oboltwice as ob

ROOT = pathlib.Path(__file__).resolve().parents[1]


class Matching(unittest.TestCase):
    def verify(self, n, m):
        injections = list(itertools.permutations(range(n), m))
        for mask in range(1 << (n*m)):
            graph = [[a for a in range(n) if mask & (1 << (n*r+a))] for r in range(m)]
            answers = [p for p in injections if all(p[r] in g for r, g in enumerate(graph))]
            pick, conflict = ob.assign(graph, n)
            if not answers:
                self.assertIsNone(pick)
                rs, aa = conflict
                self.assertGreater(len(rs), len(aa))
                self.assertEqual(set(aa), {a for r in rs for a in graph[r]})
                continue
            self.assertIn(tuple(pick), answers)
            for a, (status, options) in enumerate(ob.classify(graph, n, pick)):
                valid = sorted({p.index(a) for p in answers if a in p})
                self.assertEqual(options, valid)
                if not valid:
                    expected = "no_evidence"
                elif any(a not in p for p in answers):
                    expected = "possibly_covered"
                elif len(valid) > 1:
                    expected = "covered_receipt_unknown"
                else:
                    expected = "unique"
                self.assertEqual(status, expected)
                if expected in ("possibly_covered", "covered_receipt_unknown"):
                    alt = pick.copy()
                    for item in ob.explain(graph, n, pick, a, valid, status):
                        r = item["receipt"]-1
                        self.assertEqual(pick[r], item["allocation_A"]-1)
                        alt[r] = item["allocation_B"]-1
                    self.assertIn(tuple(alt), answers)
                    if status == "possibly_covered":
                        self.assertNotEqual(a in pick, a in alt)
                    self.assertNotEqual([i for i,x in enumerate(pick) if x == a],
                                        [i for i,x in enumerate(alt) if x == a])

    def test_all_4_by_4(self):
        self.verify(4, 4)

    def test_all_4_by_3(self):
        self.verify(4, 3)

    def test_boundaries(self):
        rows = [("x", t) for t in [89, 90, 91, 102, 103]] + [("y", 100)]
        self.assertEqual(ob.candidates(rows, [("x", 100)], 8, 2), [[1, 2, 3]])

    def test_long_path(self):
        n = 5000
        graph = [[i, i+1] for i in range(n-1)] + [[0]]
        pick, _ = ob.assign(graph, n)
        self.assertEqual(pick, list(range(1,n)) + [0])
        self.assertTrue(all(s == "unique" for s, _ in ob.classify(graph, n, pick)))

    def test_budget(self):
        with patch.object(ob, "MAX_STEPS", 1), self.assertRaises(ob.Invalid):
            ob.assign([[0], [0]], 1)
        with patch.object(ob, "MAX_EDGES", 0), self.assertRaises(ob.Invalid):
            ob.candidates([("x", 2)], [("x", 2)], 0, 0)

    def test_cli(self):
        result = subprocess.run([sys.executable, "oboltwice.py", "examples/attempts.csv",
                                 "examples/receipts.csv", "--window-ms", "100", "--explain", "1"],
                                cwd=ROOT, text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("send-A", result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual(data["counts"]["unique"], 1)
        self.assertEqual(data["findings"][0]["alternative"][0]["allocation_B"], 2)

    def test_empty_receipts(self):
        self.assertEqual(list(ob.classify([], 1, [])), [("no_evidence", [])])

    def test_reject_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "records"
            for rows in ("x,a,t,1\nx,a,t,2", "x,a,t,-1", "x,a, ,1", "x,a,t,NaN"):
                path.write_text("scope,attempt,token,time_ms\n" + rows)
                with self.assertRaises(ob.Invalid):
                    ob.records(path, "attempt")

    def test_inconsistent_batch(self):
        args = ob.arguments().parse_args([str(ROOT/"examples/attempts.csv"),
                                         str(ROOT/"examples/conflict.csv"), "--window-ms", "100"])
        data, code = ob.run(args)
        self.assertEqual(code, 1)
        self.assertEqual(data["conflict"]["shortfall"], 1)
        self.assertNotIn("findings", data)
