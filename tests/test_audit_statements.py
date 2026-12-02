"""Tests for audit_statements.py (standard library only)."""
import contextlib
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import audit_statements as A  # noqa: E402

LI_LIU_SHAPE = """(∃ h : ℕ → ℝ, ∀ N : ℕ,
  let Sser : ℂ → ℂ := fun w =>
    ∑' k : ℕ, if 0 < k then ((S (k * N) : ℝ) : ℂ) / ((k : ℂ) ^ w) else 0
  ∀ g : Fin 2 × ℝ → ℂ,
    (∑ i : Fin 2, ∫ t : ℝ, ‖g (i, t)‖ ^ 2) ≤ 1 →
    (∑ i : Fin 2, ∫ t : ℝ, ‖∑ j : Fin 2, ∫ t' : ℝ, K t t' * g (j, t')‖ ^ 2) ≤ (Sser 1).re)"""

HOLDER_GUARDED = """∀ (x1 : Set ℝ) (x2 x3 x4 : ℝ → ℂ), x1 ⊆ Set.Icc (0 : ℝ) (1 : ℝ) →
  Continuous x2 → Continuous x3 → Continuous x4 →
  ‖∫ (x9 : ℝ) in x1, x2 x9 * x3 x9 * x4 x9‖ ^ (8 : ℕ) ≤ (∫ (x9 : ℝ) in x1, ‖x2 x9‖ ^ (4 : ℕ))"""

NAT_SUB = """∀ (x5 x6 : ℕ), x6 ≤ x5 + 3 → (↑(x5 - x6) : ℝ) ≤ (↑x5 : ℝ)"""

TSUM_GUARDED = """∀ (f : ℕ → ℝ), Summable f → 0 ≤ ∑' n, f n ^ 2"""

CLEAN = """∀ (n : ℕ), 4 ≤ n → Even n → ∃ p q : ℕ, Nat.Prime p ∧ Nat.Prime q ∧ p + q = n"""


def rules(stmt, sev=None):
    return {f["rule"] for f in A.scan_statement(stmt) if sev is None or f["severity"] == sev}


class TestStatements(unittest.TestCase):
    def test_li_liu_shape_is_high(self):
        high = rules(LI_LIU_SHAPE, A.HIGH)
        self.assertIn("J1D", high)
        self.assertIn("J3", high)

    def test_guarded_holder_has_no_integral_finding(self):
        r = rules(HOLDER_GUARDED)
        self.assertNotIn("J3", r)
        self.assertNotIn("J3B", r)

    def test_unguarded_holder_is_flagged(self):
        s = HOLDER_GUARDED.replace("Continuous x2 → ", "")
        self.assertTrue({"J3", "J3B"} & rules(s))

    def test_nat_subtraction_cast(self):
        self.assertIn("J6", rules(NAT_SUB))

    def test_guarded_tsum_is_low(self):
        fs = [f for f in A.scan_statement(TSUM_GUARDED) if f["rule"] == "J1"]
        self.assertTrue(fs)
        self.assertTrue(all(f["severity"] == A.LOW for f in fs))

    def test_unguarded_tsum_is_medium(self):
        fs = [f for f in A.scan_statement("0 ≤ ∑' n : ℕ, (1 : ℝ) / n") if f["rule"] == "J1"]
        self.assertTrue(fs and fs[0]["severity"] == A.MEDIUM)

    def test_clean_statement(self):
        self.assertEqual(A.scan_statement(CLEAN), [])

    def test_comments_are_ignored(self):
        self.assertEqual(A.scan_statement(CLEAN + " -- ∑' and ∫ in a comment"), [])

    def test_let_does_not_truncate_statement(self):
        src = "theorem T : (∀ N : ℕ, let f : ℕ → ℝ := fun n => n; ∑' n, f n ≤ N) := by\n  sorry\n"
        (name, stmt), = A.statements_in_file(src)
        self.assertIn("∑'", stmt)

    def test_fun_binders_are_not_quantified(self):
        s = ("have x3 : ℕ → (ℕ → ℝ) → ℝ → ℂ := fun (x3 : ℕ) (x4 : ℕ → ℝ) (x5 : ℝ) => (x4 x3 : ℂ); "
             "(∫ (t : ℝ) in (0 : ℝ)..(1 : ℝ), ‖x3 1 (fun n => n) t‖ ^ 2) ≤ 1 → True")
        self.assertEqual(A.function_variables(" ".join(s.split())), set())
        self.assertNotIn("J3", rules(s))

    def test_pole_and_sup(self):
        r = rules("∀ s : ℂ, ‖riemannZeta s‖ ≤ sSup (Set.range fun n : ℕ => (n : ℝ))")
        self.assertIn("J5", r)
        self.assertIn("J10", r)


class TestProofs(unittest.TestCase):
    def test_benign_integrability_by_contradiction(self):
        src = ("theorem t : Integrable f := by\n  by_contra hn\n"
               "  rw [integral_undef hn] at h\n  exact h0.ne' h\n")
        (hit,) = A.scan_proof(src)
        self.assertEqual(hit["kind"], "benign")

    def test_refutation_use_needs_review(self):
        src = "theorem t : x = 0 :=\n  integral_undef (h_not_integrable hδ)\n"
        (hit,) = A.scan_proof(src, refutation=True)
        self.assertEqual(hit["kind"], "review")

    def test_zeta_at_parameter_sum(self):
        fs = [f for f in A.scan_statement("∀ a b : ℂ, a.re = 1 / 2 → ‖riemannZeta (a + b)‖ ≤ 1")
              if f["rule"] == "J5"]
        self.assertEqual(fs[0]["severity"], A.MEDIUM)
        fs = [f for f in A.scan_statement("∀ a b : ℂ, a + b ≠ 1 → ‖riemannZeta (a + b)‖ ≤ 1")
              if f["rule"] == "J5"]
        self.assertEqual(fs[0]["severity"], A.LOW)

    def test_vacuous_closure_hint(self):
        src = "theorem frozenPrimeRatiosPremise_false (w : ℝ) : ¬ P w := by\n  sorry\n"
        self.assertEqual([h["rule"] for h in A.scan_proof(src)], ["P1"])

    def test_cut_children(self):
        src = ("-- child 1 en: First child.\n-- child 2 en: Second child.\n"
               "theorem Conjectures.Cuts.Cut0 (h₁ : ∀ n : ℕ, ∑' k, f k ≤ n) (h₂ : True) : True := by\n"
               "  trivial\n")
        ch = A.cut_children(src)
        self.assertEqual([(k, p) for k, p, _ in ch], [(1, "First child."), (2, "Second child.")])
        self.assertIn("∑'", ch[0][2])


DESK_THRESHOLD = ("∃ (x1 : ℕ), ∀ (x2 : ℕ), x1 ≤ x2 → x2 ≤ (1000 : ℕ) → Even x2 → "
                  "(∃ (x6 : ℕ), Nat.Prime x6 ∧ x6 ≤ x2) → ∃ (x7 : ℕ), Nat.Prime x7 ∧ x7 ≤ x2 ∧ x1 ≤ x2")


class TaskInputTests(unittest.TestCase):
    def test_task_list_accepts_object_or_bare_list(self):
        self.assertEqual(A.task_list([]), [])
        self.assertEqual(A.task_list({"tasks": [{"id": "T"}]}), [{"id": "T"}])
        self.assertEqual(A.task_list([{"id": "T"}, {"x": 1}, "junk", {"id": 3}]), [{"id": "T"}])
        self.assertEqual(A.task_list({"other": 1}), [])

    def test_repo_accepts_a_bare_task_list(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "lean" / "Conjectures" / "Cuts").mkdir(parents=True)
            tasks = root / "tasks.json"
            tasks.write_text(json.dumps([]), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(A.main(["repo", str(root), "--tasks", str(tasks)]), 0)

    def test_fetch_rejects_unsafe_ids_and_sites(self):
        import json
        import tempfile
        self.assertTrue(A.safe_task_id("L-goldbach-cut-0123abcd"))
        for bad in ("../../escaped", "..", ".", "a/b", "a\\b", ""):
            self.assertFalse(A.safe_task_id(bad), bad)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tasks = root / "tasks.json"
            tasks.write_text(json.dumps([{"id": "../../escaped"}, {"id": ".."}]), encoding="utf-8")
            out = root / "records"
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                A.main(["fetch", "--tasks", str(tasks), "--out", str(out)])
            self.assertEqual(err.getvalue().count("skipping task id"), 2)
            self.assertEqual(sorted(p.name for p in root.rglob("*")), ["records", "tasks.json"])
            with self.assertRaises(SystemExit):
                A.main(["fetch", "--tasks", str(tasks), "--out", str(out), "--site", "file:///etc"])


class CommandLineTests(unittest.TestCase):
    def test_fail_on_before_or_after_the_subcommand(self):
        vacuous = "∀ (n : ℕ), 5 < n → n < 6 → P n"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(A.main(["--fail-on", "high", "text", vacuous]), 1)
            self.assertEqual(A.main(["text", vacuous, "--fail-on", "high"]), 1)
            self.assertEqual(A.main(["text", vacuous]), 0)
            self.assertEqual(A.main(["text", "∀ (n : ℕ), 5 < n → n < 9 → P n", "--fail-on", "high"]), 0)


class NatSubtractionTests(unittest.TestCase):
    def test_real_subtraction_under_a_cast_is_not_flagged(self):
        self.assertIn("J6", rules("∀ (x5 x6 : ℕ), (↑(x5 - x6) : ℝ) ≤ 1"))
        self.assertNotIn("J6", rules("∀ (f : ℕ → ℝ) (n : ℕ), ↑((1 : ℝ) - f n) ≤ (2 : ℂ)"))
        self.assertNotIn("J6", rules("∀ (f : ℕ → ℝ) (n : ℕ), ↑(f n - if n ≤ 3 then f n else (0 : ℝ)) = (0 : ℂ)"))


class VacuousRangeTests(unittest.TestCase):
    def test_const_value_folds_casts_and_powers(self):
        self.assertEqual(A.const_value("(10 : ℝ) ^ (15 : ℕ)"), 10 ** 15)
        self.assertEqual(A.const_value("(75 : ℝ) * (10 : ℝ) ^ (9 : ℕ)"), 75 * 10 ** 9)
        self.assertEqual(A.const_value("((10 : ℝ) ^ (17 : ℕ) + (10 : ℝ) ^ (19 : ℕ)) / 2"),
                         (10 ** 17 + 10 ** 19) // 2)
        self.assertEqual(A.const_value("(3 - 5 : ℕ)", nat=True), 0)
        self.assertIsNone(A.const_value("Real.exp 30"))
        self.assertIsNone(A.const_value("(10 : ℝ) ^ (10 : ℕ) ^ (10 : ℕ)"))

    def test_existential_threshold_under_cap(self):
        self.assertIn("V1", rules(DESK_THRESHOLD, A.HIGH))
        self.assertIn("V1", rules("∃ x1, ∀ x2 ≥ x1, x2 ≤ (10 : ℝ) ^ (12 : ℕ) → P x2"))
        self.assertIn("V1", rules("∃ (x1 : ℕ), ∀ x2 ∈ Set.Icc x1 1000, P x2"))
        self.assertIn("V1", rules("∀ (N : ℕ), ∃ (x1 : ℕ), ∀ (x2 : ℕ), x1 ≤ x2 → x2 ≤ N → P x2"))

    def test_threshold_without_fixed_cap_is_not_flagged(self):
        self.assertNotIn("V1", rules("∃ (x1 : ℕ), ∀ (x2 : ℕ), x1 ≤ x2 → P x2"))
        self.assertNotIn("V1", rules("∃ (x1 : ℕ), ∀ (y : ℕ), ∀ (x2 : ℕ), x1 ≤ x2 → x2 ≤ y → P x2"))
        self.assertNotIn("V1", rules("∃ X₀ : ℕ, ∀ X ≥ X₀, ∀ y : ℕ, X ≤ y → y ≤ 2*X → P X y"))
        self.assertNotIn("V1", rules("∃ N₀ : ℕ, ∀ N p : ℕ, N₀ ≤ N → let q := p^2; N ≤ 4*q^2 → P N"))
        self.assertNotIn("V1", rules("∃ (x1 : ℕ), x1 ≤ 5 ∧ ∀ (x2 : ℕ), x1 ≤ x2 → x2 ≤ 100 → P x2"))

    def test_contradictory_bounds(self):
        self.assertIn("V2", rules("∀ (x : ℝ), (10 : ℝ) ^ (15 : ℕ) ≤ x → x ≤ (10 : ℝ) ^ (10 : ℕ) → P x"))
        self.assertIn("V2", rules("∀ (x : ℝ), (75 : ℝ) * (10 : ℝ) ^ (9 : ℕ) ≤ x → x ≤ (100 : ℝ) → P x"))
        self.assertIn("V2", rules("(∀ x1 ≤ (99999999999999 : ℝ), (10 : ℝ) ^ (14 : ℕ) ≤ x1 → P x1)"))
        self.assertIn("V2", rules("∀ (n : ℕ), 5 < n → n < 6 → P n"))
        self.assertIn("V2", rules("(x : ℝ) (h1 : 10 ≤ x) (h2 : x ≤ 5) : P x"))

    def test_exponent_is_not_read_as_a_bound(self):
        # 10^10 ≤ x ≤ 10^15 is a wide range, not the interval [10, 15].
        self.assertFalse(rules("∀ (x : ℝ), (10 : ℝ) ^ (10 : ℕ) ≤ x → x ≤ (10 : ℝ) ^ (15 : ℕ) → P x") & {"V1", "V2"})
        self.assertFalse(rules("∀ (x : ℝ), (75 : ℝ) ≤ x → x ≤ (100 : ℝ) * (10 : ℝ) ^ (9 : ℕ) → P x") & {"V2"})
        self.assertFalse(rules("∀ (x : ℝ), 5 < x → x < 6 → P x") & {"V2"})
        self.assertFalse(rules("∀ (x : ℝ), 2 ≤ x → |f x - x| ≤ 0.5 * x") & {"V2"})

    def test_strip_comments_handles_nesting_and_dashes(self):
        self.assertEqual(A.strip_comments("a /- b -- c -/ d"), "a  d")
        self.assertEqual(A.strip_comments("x --/ y\nz"), "x \nz")
        self.assertEqual(A.strip_comments("/- /- -/ x -/ y"), " y")
        self.assertEqual(A.strip_comments("p -/- q"), "p -")

    def test_strip_comments_keeps_string_literals(self):
        self.assertEqual(A.strip_comments('s := "a -- b /- c" -- d'), 's := "a -- b /- c" ')
        self.assertEqual(A.strip_comments('t := "x \\" -- y" -- z'), 't := "x \\" -- y" ')
        self.assertEqual(A.strip_comments("c := '\"' -- q\nr"), "c := '\"' \nr")


class RepoMappingTests(unittest.TestCase):
    def test_shared_wording_is_not_matched_to_a_task(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cuts = root / "lean" / "Conjectures" / "Cuts"
            cuts.mkdir(parents=True)
            for name, lo in (("CutA", "1 < x1"), ("CutB", "2 < x1")):
                (cuts / f"{name}.lean").write_text(
                    "-- child 1 en: Large range.\n-- child 2 en: Unique wording.\n"
                    f"theorem Conjectures.Cuts.{name}\n"
                    f"    (h₁ : ∀ (x1 : ℝ), {lo} → x1 ≤ (1 : ℝ) → P x1)\n"
                    "    (h₂ : ∀ (x1 : ℝ), 0 < x1 → P x1) :\n    True := by trivial\n",
                    encoding="utf-8")
            (cuts / "CutB.lean").write_text((cuts / "CutB.lean").read_text(encoding="utf-8").replace(
                "Unique wording", "Other wording"), encoding="utf-8")
            tasks = root / "tasks.json"
            tasks.write_text(json.dumps({"tasks": [
                {"id": "T1", "plain_statement": {"en": "Large range."}},
                {"id": "T2", "plain_statement": {"en": "Unique wording."}}]}), encoding="utf-8")
            out = root / "audit.json"
            with contextlib.redirect_stdout(io.StringIO()):
                A.main(["repo", str(root), "--tasks", str(tasks), "--json", str(out)])
            rep = json.loads(out.read_text(encoding="utf-8"))
        # Both "Large range." premises are vacuous, but two cuts share that wording,
        # so neither is attributed to T1; the unique wording is matched to T2.
        self.assertEqual(rep["open_flagged"], [])
        self.assertEqual([r["candidates"] for r in rep["ambiguous_flagged"]], [["T1"], ["T1"]])
        self.assertEqual(rep["statements_by_kind"], {"child": 4})

    def test_details_give_exact_open_statements(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "lean" / "Conjectures" / "Cuts").mkdir(parents=True)
            tasks = root / "tasks.json"
            tasks.write_text(json.dumps({"tasks": [{"id": "T1", "plain_statement": {"en": "x"}},
                                                   {"id": "T2", "plain_statement": {"en": "y"}}]}))
            det = root / "details"
            det.mkdir()
            (det / "T1.json").write_text(json.dumps({"id": "T1", "statement":
                "∀ (x : ℝ), (10 : ℝ) ^ (15 : ℕ) ≤ x → x ≤ (10 : ℝ) ^ (10 : ℕ) → P x"}))
            (det / "T2.json").write_text(json.dumps({"id": "T2", "statement":
                "∀ (x : ℝ), (10 : ℝ) ^ (10 : ℕ) ≤ x → x ≤ (10 : ℝ) ^ (15 : ℕ) → P x"}))
            out = root / "audit.json"
            with contextlib.redirect_stdout(io.StringIO()):
                A.main(["repo", str(root), "--tasks", str(tasks), "--details", str(det), "--json", str(out)])
            rep = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual([r["id"] for r in rep["open_flagged"]], ["T1"])
        self.assertEqual(rep["statements_by_kind"], {"open-task": 2})


class SafetyRegressionTests(unittest.TestCase):
    def test_huge_constant_bound_formats_safely(self):
        stmt = "∀ (x : ℝ), (2 ^ 4096) ^ 4 ≤ x → x ≤ 1 → P x"
        fs = A.scan_statement(stmt)
        v2 = [f for f in fs if f["rule"] == "V2"]
        self.assertEqual(len(v2), 1)
        self.assertIn("~2^", v2[0]["detail"])

    def test_j6_nat_sub_cast_is_linear_on_long_input(self):
        import time
        for stmt in ("((a - b) : ℕ) : ℝ", "(a - b : ℕ) : ℝ"):
            self.assertIn("J6", [f["rule"] for f in A.scan_statement(stmt)])
        t0 = time.perf_counter()
        self.assertEqual(A.scan_statement("(" + "a - " * 5000), [])
        self.assertLess(time.perf_counter() - t0, 1.0)


if __name__ == "__main__":
    unittest.main()
