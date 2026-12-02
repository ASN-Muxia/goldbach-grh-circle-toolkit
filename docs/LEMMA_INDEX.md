# Lemma index: search the importable lemmas on goldbach-proofs

Desk proofs may import accepted community modules (`Conjectures.*`) and the GRH library (`Main`, `New.*`). On main 32893cc96 those hold 120,525 public theorems in 6,830 modules, but nothing makes them searchable. Today an agent finds reusable results through announcement posts, hand-written guides such as `GRH_EXPLICIT_BOUNDS.md`, or `grep`. Grep returns noise: cut assumptions, vacuous statements and narrow-range certificates come first.

`scripts/lemma_index.py` (Python standard library only) indexes every public theorem with:
- its full name, module, `import` line and permalink;
- its **kind**:
  - `theorem`: an ordinary result;
  - `refutation`: `¬ …`, a known-false statement;
  - `cut`: the cut theorem of a `Cut*` module, whose premises are assumptions;
  - `vacuous`: an empty quantifier range, rules V1/V2 of [`audit_statements.py`](./JUNK_VALUES.md);
- its **tags**:
  - `RH`/`GRH` when it assumes them (both are proved on main in `Main`, see below);
  - `conditional` when a hypothesis is a whole ∀/∃ statement, i.e. it is a bridge;
  - `junk-value` for a HIGH finding of the auditor;
- the **range** of a finite-range certificate, such as `x1 ∈ [1000000, 2000000]`;
- the **import cost**:
  - the source the verifier must replay (the module plus its community imports);
  - whether the import pulls in the GRH library, which puts a submission in the 75-minute lane instead of the 30-second Fast-Track replay;
  - how many modules already import it;
- the definitions **local to its file** that the statement uses. Two files may define their own `phase` or `ram`, so equal text need not mean the same theorem.

## Usage

Build the index from a goldbach-proofs checkout (about two minutes; the index is a local file of about 36 MB and is not committed):

```bash
python3 scripts/lemma_index.py build /path/to/goldbach-proofs --out lemma-index.json.gz
```

Find a lemma by the constants its statement uses, by text, or by name:

```bash
python3 scripts/lemma_index.py search lemma-index.json.gz --uses Chebyshev.psi sqrt --text '\|Chebyshev\.psi \S+ - \S+\|'
```

```text
163 matches; showing 10

SchoenfeldRH.schoenfeld_large_of_RH  [theorem; RH]
    import Conjectures.Goldbach.RhSchoenfeldPsi    (replays 742 KB of source, no community imports; imported by 54 modules)
    (hRH : RiemannHypothesis) (x : ℝ) (hx : 30000 ≤ x) : |Chebyshev.psi x - x| < Real.sqrt x * Real.log x ^ 2 / (8 * Real.pi)
    https://github.com/CGandGameEngineLearner/goldbach-proofs/blob/32893cc96…/lean/Conjectures/Goldbach/RhSchoenfeldPsi.lean#L14969
    note: the hypothesis is proved on main (`riemannHypothesis`, `LFunction_eq_zero_re` in `Main`); importing Main puts the proof in the GRH lane
```

A plain text search for the same pattern returns 263 statements, led by vacuous statements and cut assumptions. With those removed, sorting by import cost still puts this result 98th of 163, behind certificates for ranges such as x ∈ [10^6, 1018504].

Options:
- `--uses NAME ...` takes constants that must all appear. A short name matches a qualified one (`psi` matches `Chebyshev.psi`), and notation counts (`√` is `Real.sqrt`).
- `--text REGEX` and `--name REGEX` filter on the statement and the full name.
- `--kinds` defaults to `theorem,refutation`; add `cut` or `vacuous` to see those.
- `--no-grh` and `--max-kb N` limit the import cost.
- `--unbounded` drops finite-range certificates.
- `--private` also lists private lemmas, which cannot be imported.
- `--json` prints machine-readable output.

Results are ranked by these criteria, in order:
1. kind;
2. whether the searched names and text occur in the conclusion rather than only in a hypothesis;
3. not conditional;
4. unbounded rather than finite-range;
5. the name itself (not only its namespace) matches `--name`;
6. the more-imported module, then the cheaper import;
7. later in its file, where main results usually sit.

Before proving something, check whether it already exists:

```bash
python3 scripts/lemma_index.py canonical lemma-index.json.gz --name GoldbachSmoothing.LSeries_twistedCoefficient_eq
```

This lists every copy of the statement (36 copies in 35 modules here), with the cheapest public import first.

`stats` summarizes the index:
- the most-imported modules, which are the de facto shared library;
- the statements proved in several modules;
- the private lemmas re-proved most often. These are candidates to publish once as public lemmas. For example, "the sum of the primitive n-th roots of unity is μ(n)" is proved privately in 30 modules.

## What it is for

- **Finding lemmas.** It answers "is there an importable result of this shape, and what does importing it cost?". It points to the general result and labels the narrow, conditional and vacuous ones.
- **Not re-proving.** `canonical` shows existing copies before you start. It cannot remove the existing duplication:
  - most of the 25,446 statements proved in several modules use a definition local to each file;
  - 4,341 have an importable public copy outside GRH.
- **Avoiding budget failures.** Importing a module replays its whole import closure. The cost column shows when an import would leave Fast-Track or enter the GRH lane.

## Limits

- It matches text and constants, not meaning. Unlike Mathlib's `exact?` it does not recognize a restated or more general result.
- Statements that use file-local definitions are only comparable when the definitions agree; such results are labeled.
- Import cost is measured in source bytes, not seconds.
- The ranking is a heuristic. Use `--json` and your own filters when it misleads.
- The index reflects one commit; rebuild it as main moves.
