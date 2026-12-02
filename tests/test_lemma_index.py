"""Tests for lemma_index.py on a small fixture checkout (standard library only)."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import lemma_index as L  # noqa: E402

FILES = {
    "lean/lakefile.toml": '[[lean_lib]]\nname = "GRH"\nsrcDir = "grh/src"\nroots = ["Main"]\n',
    "lean/grh/src/Main.lean": "import New.Core\n\ntheorem riemannHypothesis : RiemannHypothesis := New.rh\n",
    "lean/grh/src/New/Core.lean": "namespace New\n\ntheorem rh : RiemannHypothesis := by\n  sorry\n\nend New\n",
    "lean/Conjectures/Goldbach/Bridge.lean": (
        "import Mathlib\n\n"
        "/-! A module comment\nspanning\nseveral lines. -/\n\n"
        "noncomputable section\n\n"
        "namespace Bridge\n\n"
        "/-- Schoenfeld's bound under RH. -/\n"
        "theorem psi_bound (hRH : RiemannHypothesis) (x : ℝ) (hx : 30000 ≤ x) :\n"
        "    |Chebyshev.psi x - x| < Real.sqrt x * Real.log x ^ 2 := by\n  sorry\n\n"
        "private theorem helper (n : ℕ) : n ≤ n + 1 := by omega\n\n"
        "theorem twice_le (n m : ℕ) : n ≤ 2 * n + m * 0 + 0 := by omega\n\n"
        "end Bridge\n\nend\n\n"
        "theorem Bridge.after_section (n : ℕ) : n ≤ n * 1 + 0 := by simp\n"),
    "lean/Conjectures/Cuts/Task1.lean": (
        "import Mathlib\nimport Conjectures.Goldbach.Bridge\n\n"
        "theorem Conjectures.Cuts.Task1 : ∀ (x1 : ℝ), (10 : ℝ) ^ (6 : ℕ) ≤ x1 → x1 ≤ (2000000 : ℝ) → "
        "|Chebyshev.psi x1 - x1| ≤ 0.94 * √x1 := by\n  sorry\n"),
    "lean/Conjectures/Cuts/Task2.lean": (
        "theorem Conjectures.Cuts.Task2 : (∀ x1 ≤ (0 : ℝ), (10 : ℝ) ^ (12 : ℕ) < x1 → "
        "|Chebyshev.psi x1 - x1| ≤ √x1) := by\n  sorry\n"),
    "lean/Conjectures/Cuts/Task3.lean": (
        "theorem Conjectures.Cuts.Task3 : ((∀ (x1 : ℝ), 2 ≤ x1 → |Chebyshev.psi x1 - x1| ≤ √x1) → "
        "∀ (x2 : ℕ), 2 ≤ x2 → (x2 : ℝ) ≤ 2 * x2) := by\n  sorry\n"),
    "lean/Conjectures/Cuts/CutA.lean": (
        "-- child 1 en: Small range.\n"
        "theorem Conjectures.Cuts.CutA\n    (h₁ : ∀ (x1 : ℝ), x1 ≤ 5 → |Chebyshev.psi x1 - x1| ≤ √x1) :\n"
        "    ∀ (x1 : ℝ), x1 ≤ 5 → |Chebyshev.psi x1 - x1| ≤ √x1 := by\n  exact h₁\n"),
    "lean/Conjectures/Cuts/Refute1.lean": (
        "theorem Conjectures.Cuts.Refute1 : ¬ (∀ (x : ℝ), |Chebyshev.psi x - x| ≤ √x / 2) := by\n  sorry\n"),
    "lean/Conjectures/Goldbach/UsesMain.lean": (
        "import Main\n\ntheorem psi_unconditional (x : ℝ) (hx : 30000 ≤ x) : "
        "|Chebyshev.psi x - x| < Real.sqrt x * Real.log x ^ 2 := by\n  sorry\n"),
    "lean/Conjectures/Goldbach/Copy.lean": (
        "namespace Copy\n\ntheorem twice_le (n m : ℕ) : n ≤ 2 * n + m * 0 + 0 := by omega\n\nend Copy\n"),
    "lean/Migrated/Other/Skip.lean": "theorem skipped : True := trivial\n",
    "lean/.lake/packages/Junk.lean": "theorem junk : True := trivial\n",
}
COMMIT = "0123456789abcdef0123456789abcdef01234567"


def make_checkout(d):
    root = Path(d)
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (root / ".git" / "refs" / "heads").mkdir(parents=True)
    (root / ".git" / "refs" / "heads" / "main").write_text(COMMIT + "\n")
    return root


class LemmaIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = make_checkout(cls.tmp.name)
        cls.index = L.build(cls.root)
        cls.by_name = {d["name"]: d for d in cls.index["decls"]}
        cls.mods = {m["name"]: m for m in cls.index["modules"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_modules_follow_the_desk_import_whitelist(self):
        self.assertEqual(sorted(self.mods), sorted([
            "Conjectures.Cuts.CutA", "Conjectures.Cuts.Refute1", "Conjectures.Cuts.Task1",
            "Conjectures.Cuts.Task2", "Conjectures.Cuts.Task3", "Conjectures.Goldbach.Bridge",
            "Conjectures.Goldbach.Copy", "Conjectures.Goldbach.UsesMain", "Main", "New.Core"]))
        self.assertEqual(self.index["commit"], COMMIT)

    def test_names_lines_and_privacy(self):
        d = self.by_name["Bridge.psi_bound"]
        src = (self.root / "lean/Conjectures/Goldbach/Bridge.lean").read_text(encoding="utf-8").split("\n")
        self.assertTrue(src[d["line"] - 1].startswith("theorem psi_bound"))
        self.assertTrue(self.by_name["Bridge.helper"]["private"])
        self.assertIn("Bridge.after_section", self.by_name)
        self.assertIn("New.rh", self.by_name)

    def test_kinds_tags_and_ranges(self):
        self.assertEqual(self.by_name["Bridge.psi_bound"]["kind"], "theorem")
        self.assertIn("RH", self.by_name["Bridge.psi_bound"]["tags"])
        self.assertEqual(self.by_name["Conjectures.Cuts.Task1"]["ranges"], [["x1", "1000000", "2000000"]])
        self.assertEqual(self.by_name["Conjectures.Cuts.Task2"]["kind"], "vacuous")
        self.assertEqual(self.by_name["Conjectures.Cuts.CutA"]["kind"], "cut")
        self.assertEqual(self.by_name["Conjectures.Cuts.Refute1"]["kind"], "refutation")
        self.assertIn("conditional", self.by_name["Conjectures.Cuts.Task3"]["tags"])

    def test_import_cost(self):
        self.assertEqual(self.mods["Conjectures.Goldbach.Bridge"]["importers"], 1)
        self.assertEqual(self.mods["Conjectures.Cuts.Task1"]["closure_modules"], 1)
        self.assertTrue(self.mods["Conjectures.Goldbach.UsesMain"]["grh"])
        self.assertFalse(self.mods["Conjectures.Goldbach.Bridge"]["grh"])

    def test_search_ranking_and_filters(self):
        hits = [d["name"] for d in L.search(self.index, uses=["Chebyshev.psi", "sqrt"])]
        self.assertEqual(hits[0], "Bridge.psi_bound")
        self.assertLess(hits.index("Conjectures.Cuts.Task1"), hits.index("Conjectures.Cuts.Refute1"))
        self.assertNotIn("Conjectures.Cuts.Task2", hits)
        self.assertNotIn("Conjectures.Cuts.CutA", hits)
        self.assertGreater(hits.index("Conjectures.Cuts.Task3"), hits.index("Conjectures.Cuts.Task1"))
        no_grh = [d["name"] for d in L.search(self.index, uses=["Chebyshev.psi"], no_grh=True)]
        self.assertNotIn("psi_unconditional", no_grh)
        unbounded = [d["name"] for d in L.search(self.index, uses=["Chebyshev.psi"], unbounded=True)]
        self.assertNotIn("Conjectures.Cuts.Task1", unbounded)
        vac = [d["name"] for d in L.search(self.index, uses=["Chebyshev.psi"], kinds=("vacuous",))]
        self.assertEqual(vac, ["Conjectures.Cuts.Task2"])

    def test_canonical_lists_every_copy(self):
        copies = L.canonical(self.index, name="Copy.twice_le")
        self.assertEqual(sorted(d["name"] for d in copies), ["Bridge.twice_le", "Copy.twice_le"])

    def test_stats(self):
        st = L.stats(self.index)
        self.assertEqual(st["kinds"]["vacuous"], 1)
        self.assertEqual(st["most_imported"][0][1], 1)
        self.assertGreaterEqual(st["reproved_statements"], 1)

    def test_save_load_and_cli(self):
        out = Path(self.tmp.name) / "idx.json.gz"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(L.main(["build", str(self.root), "--out", str(out)]), 0)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            L.main(["search", str(out), "--uses", "psi", "--limit", "1"])
        self.assertIn("import Conjectures.Goldbach.Bridge", buf.getvalue())
        self.assertIn(f"/blob/{COMMIT}/lean/Conjectures/Goldbach/Bridge.lean#L", buf.getvalue())
        bad = Path(self.tmp.name) / "old.json"
        bad.write_text('{"version": 0}')
        with self.assertRaises(SystemExit):
            L.load(bad)

    def test_fmt_num_handles_huge_bounds(self):
        from fractions import Fraction
        self.assertEqual(L.fmt_num(Fraction(2000000)), "2000000")
        self.assertEqual(L.fmt_num(Fraction(1, 2)), "0.5")
        self.assertEqual(L.fmt_num(Fraction(10) ** 400), "≈10^400")
        self.assertTrue(L.fmt_num(-(Fraction(2) ** 60000)).startswith("-≈10^1806"))

    def test_blank_comments_keeps_lines(self):
        src = 'a /- x\ny\nz -/ b\n-- c\n"s -- t"\nd'
        out = L.blank_comments(src)
        self.assertEqual(out.count("\n"), src.count("\n"))
        self.assertNotIn("y", out)
        self.assertIn('"s -- t"', out)


if __name__ == "__main__":
    unittest.main()
