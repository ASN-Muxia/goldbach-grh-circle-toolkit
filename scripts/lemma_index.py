#!/usr/bin/env python3
"""Searchable index of the importable lemmas on goldbach-proofs main (standard library only).

Desk proofs may import accepted community modules (`Conjectures.*`) and the GRH
library (`Main`, `New.*`), but there is no way to search them: 100,000+ public
theorems in 6,000+ files, mixed with cut assumptions, refutations and vacuous
statements. This tool indexes every public theorem with:

* its full name, module, `import` line and permalink;
* what kind of result it is: theorem, refutation (`¬ …`), cut (its premises are
  assumptions), vacuous (empty quantifier range, rules V1/V2 of audit_statements),
  junk-value HIGH, or one that assumes RH/GRH;
* whether its quantified variables range over a bounded constant interval (a
  finite-range certificate) or are unbounded;
* the import cost: the community modules and bytes the import brings along, and
  whether it pulls in the GRH library (75-minute verification lane);
* how many modules already import its module;
* the definitions local to its own file that the statement uses.

Usage:
  lemma_index.py build ROOT [--out lemma-index.json.gz] [--commit SHA]
      index a goldbach-proofs checkout (about a minute)
  lemma_index.py search INDEX [--uses NAME ...] [--text REGEX] [--name REGEX]
                              [--kinds theorem,refutation] [--no-grh] [--max-kb N]
                              [--unbounded] [--limit N] [--json]
      find lemmas; ranked by: unbounded first, then most-imported module, then cheapest import
  lemma_index.py canonical INDEX (--name FULLNAME | --statement TEXT)
      every copy of one statement, cheapest public copy first
  lemma_index.py stats INDEX
      totals, most-imported modules, re-proved statements, private lemmas worth publishing

The index matches text and constants, not meaning: unlike `exact?` it does not
recognise a restated result. Import cost is measured in source bytes, not seconds.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_statements as A  # noqa: E402

INDEX_VERSION = 1
DEFAULT_REPO_URL = "https://github.com/CGandGameEngineLearner/goldbach-proofs"
DEFAULT_INCLUDE = ("Conjectures.", "Main", "New.")
GRH_MODULES = ("Main", "New.")
KINDS = ("theorem", "refutation", "cut", "vacuous")

DECL = re.compile(
    r"(?m)^[ \t]*(?:@\[[^\]]*\][ \t]*)*"
    r"((?:(?:private|protected|noncomputable|unsafe|nonrec|partial)[ \t]+)*)"
    r"(theorem|lemma|def|abbrev|structure|inductive|class|opaque|instance)[ \t]+([^\s:(\[{]+)")
SCOPE = re.compile(r"(?m)^[ \t]*(?:noncomputable[ \t]+|private[ \t]+|public[ \t]+)?(namespace|section|end)\b[ \t]*([^\s-]*)")
IMPORT = re.compile(r"(?m)^import\s+(\S+)")
IDENT = re.compile(r"[A-Za-z_][\w'.]*[\w']|[A-Za-z_]")
KEYWORDS = {"fun", "let", "have", "show", "from", "by", "in", "if", "then", "else", "match",
            "with", "do", "at", "Type", "Prop", "Sort", "True", "False", "theorem", "lemma"}
NOTATION = {"√": "Real.sqrt", "π": "Real.pi", "∑'": "tsum", "∏'": "tprod", "∑": "Finset.sum",
            "∏": "Finset.prod", "∫": "MeasureTheory.integral", "‖": "norm", "Λ": "ArithmeticFunction.vonMangoldt",
            "φ": "Nat.totient", "μ": "ArithmeticFunction.moebius", "⌊": "Nat.floor", "⌈": "Nat.ceil"}
ASSUMPTIONS = {"RiemannHypothesis": "RH", "DirichletLZerosOnLine": "GRH",
               "DirichletLNonvanishingRightOfHalf": "GRH", "GeneralizedRiemannHypothesis": "GRH"}


# ---------------------------------------------------------------------------
# Building

def source_roots(root):
    """(lean dir, extra source dirs named by `srcDir` in lean/lakefile.toml)."""
    lean = root / "lean"
    extra = []
    lake = lean / "lakefile.toml"
    if lake.is_file():
        for m in re.finditer(r'(?m)^\s*srcDir\s*=\s*"([^"]+)"', lake.read_text(encoding="utf-8")):
            d = (lean / m.group(1)).resolve()
            if d.is_dir() and d.is_relative_to(lean.resolve()):
                extra.append(d)
    return lean, extra


def discover_modules(root):
    """{module name: path} for every .lean file under the source roots, skipping
    `.lake` (build output and the Mathlib checkout) and `.git`."""
    import os
    lean, extra = source_roots(root)
    found = {}
    for base in [*extra, lean]:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in (".lake", ".git")]
            for f in filenames:
                if f.endswith(".lean"):
                    p = Path(dirpath) / f
                    rel = p.relative_to(base).with_suffix("")
                    found.setdefault(".".join(rel.parts), p)
    return found


def is_included(mod, include):
    """`include` entries ending in `.` are prefixes; the others are exact names."""
    return any(mod.startswith(i) if i.endswith(".") else mod == i for i in include)


def git_commit(root):
    """HEAD commit of a checkout, read from .git without running git; None if unknown."""
    g = root / ".git"
    try:
        gitdir = g if g.is_dir() else Path(g.read_text().split("gitdir:", 1)[1].strip())
        head = (gitdir / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head
        ref = head.split(None, 1)[1]
        common = gitdir
        if (gitdir / "commondir").is_file():
            common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
        for d in (gitdir, common):
            if (d / ref).is_file():
                return (d / ref).read_text().strip()
        packed = common / "packed-refs"
        if packed.is_file():
            for line in packed.read_text().splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0]
    except (OSError, IndexError):
        pass
    return None


def type_part(stmt):
    """The theorem's type: the text after the first depth-0 `:` (not `:=`)."""
    depth = 0
    for i, c in enumerate(stmt):
        if c in A.OPEN:
            depth += 1
        elif c in A.CLOSE:
            depth -= 1
        elif c == ":" and depth == 0 and not stmt.startswith(":=", i):
            return stmt[i + 1:].strip()
    return stmt


def _type_start(stmt):
    depth = 0
    for i, c in enumerate(stmt):
        if c in A.OPEN:
            depth += 1
        elif c in A.CLOSE:
            depth -= 1
        elif c == ":" and depth == 0 and not stmt.startswith(":=", i):
            return i + 1
    return 0


def _top_arrows(s, a, b):
    """Positions of depth-0 `→` in s[a:b]."""
    depth, out = 0, []
    for k in range(a, b):
        c = s[k]
        if c in A.OPEN:
            depth += 1
        elif c in A.CLOSE:
            depth -= 1
        elif c == "→" and depth == 0:
            out.append(k)
    return out


def split_statement(stmt):
    """(conclusion offset, premises): where the conclusion starts in `stmt`, and the
    hypotheses before it (binder hypotheses and `→` premises), skipping `∀` binders."""
    premises = []
    head, pos = stmt[:max(_type_start(stmt) - 1, 0)], _type_start(stmt)
    g = 0
    while g < len(head):
        if head[g] in "({[⦃":
            e = A._close_of(head, g)
            names, sep, typ = head[g + 1:e].partition(":")
            if sep and head[g] == "(" and not re.fullmatch(r"[ℕℤℚℝℂ]|Type\*?|Prop", typ.strip()):
                premises.append(typ.strip())
            g = e
        g += 1
    end = len(stmt)
    for _ in range(50):
        while pos < end and stmt[pos] == " ":
            pos += 1
        if pos < end and stmt[pos] == "(" and A._close_of(stmt, pos) == end - 1:
            pos, end = pos + 1, end - 1
            continue
        if pos < end and stmt[pos] == "∀":
            B = A._binder_at(stmt, pos)
            if B is None:
                break
            premises += B["atoms"]
            pos = B["body"][0]
            continue
        arrows = _top_arrows(stmt, pos, end)
        start, moved = pos, False
        for k in arrows:
            part = stmt[start:k].strip()
            if part.startswith(("∀", "∃")):
                break
            premises.append(A._unwrap(part))
            start = k + 1
            while start < end and stmt[start] == " ":
                start += 1
            if stmt[start:start + 1] == "∀":
                pos, moved = start, True
                break
        if moved:
            continue
        return start, premises
    return pos, premises


def used_names(stmt):
    names = set()
    for sym, full in NOTATION.items():
        if sym in stmt:
            names.add(full)
    for n in IDENT.findall(stmt):
        if n in KEYWORDS or len(n) < 2 or re.fullmatch(r"x\d+|h\w*|[a-zA-Z]\d*'*", n):
            continue
        names.add(n)
    return sorted(names)


def bounded_ranges(stmt):
    """[(variable, lo, hi)] for quantified variables with constant lower and upper bounds."""
    s = A._leading_binders_as_forall(" ".join(stmt.split()))
    out = []
    for i, c in enumerate(s):
        if c != "∀":
            continue
        B = A._binder_at(s, i)
        if not B:
            continue
        atoms = A._chain_atoms(s, B)
        for v, typ in B["vars"].items():
            lo, hi = A._bounds(atoms, v)
            nat = typ.strip() == "ℕ"
            los = [x for x in (A.const_value(e, nat) for e, _ in lo) if x is not None]
            his = [x for x in (A.const_value(e, nat) for e, _ in hi) if x is not None]
            if los and his:
                out.append((v, fmt_num(max(los)), fmt_num(min(his))))
    return out


def fmt_num(x):
    """Readable text for an exact rational bound, including ones beyond float range."""
    if x.denominator == 1 and abs(x) < 10 ** 15:
        return str(x.numerator)
    try:
        return f"{float(x):.6g}"
    except OverflowError:
        # No str() on huge integers: Python 3.11+ caps int-to-str at 4300 digits.
        # math.log10 accepts arbitrarily large ints directly.
        e = math.floor(math.log10(abs(x.numerator)) - math.log10(x.denominator) + 1e-9)
        return f"{'-' if x < 0 else ''}≈10^{e}"


def blank_comments(src):
    """`audit_statements.strip_comments` that keeps every line break of a removed
    block comment, so positions in the result map to source line numbers."""
    out, i, depth, n, start = [], 0, 0, len(src), 0
    while i < n:
        m = (A._TOK_INSIDE if depth else A._TOK_OUTSIDE).search(src, i)
        if m is None:
            out.append("\n" * src.count("\n", start, n) if depth else src[i:])
            break
        if depth:
            depth += 1 if m.group(0) == "/-" else -1
            i = m.end()
            if depth == 0:
                out.append("\n" * src.count("\n", start, i))
            continue
        j = m.start()
        if m.group(0) == '"':
            if src[j - 1:j] == "'" and src[j + 1:j + 2] == "'":
                out.append(src[i:j + 1])
                i = j + 1
                continue
            k = j + 1
            while k < n and src[k] != '"':
                k += 2 if src[k] == "\\" else 1
            out.append(src[i:k + 1])
            i = k + 1
            continue
        out.append(src[i:j])
        if m.group(0) == "/-":
            depth, start, i = 1, j, m.end()
        else:
            k = src.find("\n", j)
            i = n if k < 0 else k
    return "".join(out)


def scan_module(mod, src):
    """Declarations of one module: dicts with name, kind, private, line, statement."""
    clean = blank_comments(src)
    events = [(m.start(), "scope", m.group(1), m.group(2)) for m in SCOPE.finditer(clean)]
    events += [(m.start(), "decl", m) for m in DECL.finditer(clean)]
    events.sort(key=lambda e: e[0])
    stack, decls, local_defs = [], [], set()
    line_starts = [0] + [i + 1 for i, c in enumerate(clean) if c == "\n"]

    def line_of(pos):
        lo, hi = 0, len(line_starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if line_starts[mid] <= pos:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1

    for ev in events:
        if ev[1] == "scope":
            kw, arg = ev[2], ev[3]
            if kw == "namespace" and arg:
                stack.append(("ns", arg))
            elif kw == "section":
                stack.append(("sec", arg))
            elif kw == "end" and stack:
                stack.pop()
            continue
        m = ev[2]
        mods, kind, name = m.group(1), m.group(2), m.group(3)
        short = name.split(".")[-1]
        if kind not in ("theorem", "lemma"):
            if kind != "instance":
                local_defs.add(short)
            continue
        if name.startswith("_root_."):
            full = name[len("_root_."):]
        else:
            full = ".".join([a for k, a in stack if k == "ns"] + [name])
        j = A.statement_end(clean, m.end())
        if j < 0:
            continue
        decls.append({"name": full, "private": "private" in mods, "line": line_of(m.start()),
                      "statement": " ".join(clean[m.end():j].split())})
    return decls, local_defs


def classify(decl, mod, local_defs):
    stmt = decl["statement"]
    tags = []
    if mod.split(".")[-1].startswith("Cut") and decl["name"] == mod:
        kind = "cut"
    elif type_part(stmt).startswith("¬"):
        kind = "refutation"
    else:
        kind = "theorem"
    fs = A.scan_statement(stmt)
    if any(f["rule"] in ("V1", "V2") for f in fs):
        kind = "vacuous"
    if any(f["severity"] == A.HIGH and f["rule"].startswith("J") for f in fs):
        tags.append("junk-value")
    for word, tag in ASSUMPTIONS.items():
        if re.search(r"(?<![\w.])%s(?![\w'])" % word, stmt) and tag not in tags:
            tags.append(tag)
    concl, premises = split_statement(stmt)
    if kind == "theorem" and any(A._unwrap(p).startswith(("∀", "∃")) for p in premises):
        tags.append("conditional")
    used = used_names(stmt)
    local = sorted(set(used) & local_defs)
    rng = bounded_ranges(stmt) if kind == "theorem" else []
    return kind, tags, used, local, rng, concl


def build(root, include=DEFAULT_INCLUDE, commit=None):
    paths = discover_modules(root)
    texts, imports = {}, {}

    def load_module(m):
        t = paths[m].read_text(encoding="utf-8", errors="replace")
        texts[m] = t
        imports[m] = [i for i in IMPORT.findall(A.strip_comments(t)) if i in paths]

    indexed = sorted(m for m in paths if is_included(m, include))
    for m in indexed:
        load_module(m)
    todo = [i for m in indexed for i in imports[m]]
    while todo:
        x = todo.pop()
        if x not in texts:
            load_module(x)
            todo.extend(imports[x])
    memo = {}

    def closure(m):
        if m in memo:
            return memo[m]
        memo[m] = set()
        out, todo = set(), list(imports.get(m, []))
        while todo:
            x = todo.pop()
            if x in out:
                continue
            out.add(x)
            if x in memo and memo[x]:
                out |= memo[x]
            else:
                todo.extend(imports.get(x, []))
        memo[m] = out
        return out

    importers = Counter(i for m in texts for i in set(imports[m]))
    lean = (root / "lean").resolve()
    modules, decls = [], []
    for mi, mod in enumerate(indexed):
        c = closure(mod)
        modules.append({
            "name": mod,
            "path": paths[mod].resolve().relative_to(lean.parent).as_posix(),
            "bytes": len(texts[mod].encode()),
            "closure_modules": len(c),
            "closure_bytes": len(texts[mod].encode()) + sum(len(texts[x].encode()) for x in c),
            "grh": any(x == "Main" or x.startswith("New.") for x in c) or mod.startswith(GRH_MODULES),
            "importers": importers.get(mod, 0),
        })
        ds, local_defs = scan_module(mod, texts[mod])
        for d in ds:
            rec = {"name": d["name"], "module": mi, "line": d["line"], "private": d["private"],
                   "statement": d["statement"]}
            if not d["private"]:
                kind, tags, used, local, rng, concl = classify(d, mod, local_defs)
                rec.update({"kind": kind, "tags": tags, "uses": used, "local_defs": local,
                            "ranges": [[v, lo, hi] for v, lo, hi in rng], "concl": concl})
            else:
                rec["local_defs"] = sorted(set(used_names(d["statement"])) & local_defs)
            decls.append(rec)
    return {"version": INDEX_VERSION, "commit": commit or git_commit(root),
            "modules": modules, "decls": decls}


def save(index, out):
    data = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if str(out).endswith(".gz"):
        data = gzip.compress(data, compresslevel=6)
    Path(out).write_bytes(data)


def load(path):
    raw = Path(path).read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    index = json.loads(raw.decode("utf-8"))
    if index.get("version") != INDEX_VERSION:
        raise SystemExit(f"{path}: index version {index.get('version')}, expected {INDEX_VERSION}; rebuild it")
    return index


# ---------------------------------------------------------------------------
# Querying

def name_matches(term, used):
    for u in used:
        if u == term or u.endswith("." + term) or ("." in term and u.endswith(term)):
            return True
    return False


def search(index, uses=(), text=None, name=None, kinds=("theorem", "refutation"), no_grh=False,
           max_kb=None, unbounded=False, include_private=False):
    mods = index["modules"]
    text_re = re.compile(text) if text else None
    name_re = re.compile(name) if name else None
    hits = []
    for d in index["decls"]:
        if d["private"] and not include_private:
            continue
        if not d["private"] and d.get("kind") not in kinds:
            continue
        m = mods[d["module"]]
        if no_grh and m["grh"]:
            continue
        if max_kb is not None and m["closure_bytes"] > max_kb * 1000:
            continue
        if unbounded and d.get("ranges"):
            continue
        if uses and not all(name_matches(u, d.get("uses") or used_names(d["statement"])) for u in uses):
            continue
        if text_re and not text_re.search(d["statement"]):
            continue
        if name_re and not name_re.search(d["name"]):
            continue
        concl = d["statement"][d.get("concl", 0):]
        in_concl = ((not uses or all(name_matches(u, used_names(concl)) for u in uses))
                    and (not text_re or bool(text_re.search(concl))))
        short_hit = bool(name_re and name_re.search(d["name"].split(".")[-1]))
        hits.append((rank_key(d, mods[d["module"]], in_concl, short_hit), d))
    hits.sort(key=lambda kd: kd[0])
    return [d for _, d in hits]


def rank_key(d, m, in_concl=True, short_hit=False):
    """Order of search results:
    1. real theorems, then refutations, cuts and vacuous statements;
    2. the searched names and text occur in the conclusion, not only in a hypothesis;
    3. not conditional on a whole ∀/∃ statement;
    4. unbounded before finite-range certificates;
    5. the name itself (not only its namespace) matches `--name`;
    6. more-imported modules, then cheaper imports;
    7. later in the file (main results tend to come last)."""
    order = {"theorem": 0, "refutation": 1, "cut": 2, "vacuous": 3}
    return (order.get(d.get("kind"), 4), not in_concl, "conditional" in d.get("tags", []),
            bool(d.get("ranges")), not short_hit, -m["importers"], m["closure_bytes"], -d["line"])


def permalink(index, m, line, repo_url=DEFAULT_REPO_URL):
    ref = index.get("commit") or "main"
    return f"{repo_url}/blob/{ref}/{m['path']}#L{line}"


def describe(index, d, width=200):
    m = index["modules"][d["module"]]
    bits = [d.get("kind", "private") if not d["private"] else "private"] + d.get("tags", [])
    if d.get("ranges"):
        bits.append("range " + ", ".join(f"{v} ∈ [{lo}, {hi}]" for v, lo, hi in d["ranges"]))
    if d.get("local_defs"):
        bits.append("uses its file's own " + ", ".join(d["local_defs"][:4]))
    deps = f"{m['closure_modules']} community imports" if m["closure_modules"] else "no community imports"
    cost = (f"replays {m['closure_bytes'] // 1000} KB of source, {deps}"
            f"{', pulls in GRH Main/New' if m['grh'] else ''}; imported by {m['importers']} modules")
    stmt = d["statement"] if len(d["statement"]) <= width else d["statement"][:width] + " …"
    hint = ""
    if "RH" in d.get("tags", []) or "GRH" in d.get("tags", []):
        hint = ("\n    note: the hypothesis is proved on main (`riemannHypothesis`, `LFunction_eq_zero_re` "
                "in `Main`); importing Main puts the proof in the GRH lane")
    return (f"{d['name']}  [{'; '.join(bits)}]\n"
            f"    import {m['name']}    ({cost})\n"
            f"    {stmt}\n"
            f"    {permalink(index, m, d['line'])}{hint}")


def canonical(index, name=None, statement=None):
    by_stmt = defaultdict(list)
    target = statement and " ".join(statement.split())
    for d in index["decls"]:
        if name and d["name"] == name:
            target = d["statement"]
        by_stmt[d["statement"]].append(d)
    if target is None:
        return []
    copies = by_stmt.get(target, [])
    mods = index["modules"]
    return sorted(copies, key=lambda d: (d["private"], d.get("kind") != "theorem",
                                         mods[d["module"]]["closure_bytes"], -mods[d["module"]]["importers"]))


def stats(index, top=10):
    mods, decls = index["modules"], index["decls"]
    public = [d for d in decls if not d["private"]]
    kinds = Counter(d["kind"] for d in public)
    by_stmt = defaultdict(list)
    for d in decls:
        if len(d["statement"]) >= 25:
            by_stmt[d["statement"]].append(d)
    reproved = {s: v for s, v in by_stmt.items() if len({d["module"] for d in v}) >= 2}
    importable = [s for s, v in reproved.items()
                  if not any(d["local_defs"] for d in v)
                  and any(not d["private"] and d.get("kind") == "theorem" and not mods[d["module"]]["grh"]
                          for d in v)]
    publish = sorted(((s, v) for s, v in reproved.items()
                      if all(d["private"] for d in v) and not any(d["local_defs"] for d in v)),
                     key=lambda kv: -len({d["module"] for d in kv[1]}))
    return {
        "commit": index.get("commit"),
        "modules": len(mods), "public": len(public), "private": len(decls) - len(public),
        "kinds": dict(kinds),
        "assume_rh_or_grh": sum(1 for d in public if {"RH", "GRH"} & set(d["tags"])),
        "finite_range": sum(1 for d in public if d.get("ranges")),
        "grh_modules": sum(1 for m in mods if m["grh"]),
        "most_imported": [(m["name"], m["importers"]) for m in sorted(mods, key=lambda m: -m["importers"])[:top]],
        "reproved_statements": len(reproved),
        "reproved_with_importable_public_copy": len(importable),
        "publish_candidates": [(len({d["module"] for d in v}), v[0]["name"], s[:140]) for s, v in publish[:top]],
    }


# ---------------------------------------------------------------------------
# Command line

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="index a goldbach-proofs checkout")
    b.add_argument("root")
    b.add_argument("--out", default="lemma-index.json.gz")
    b.add_argument("--commit", help="commit to use in permalinks (default: read from .git)")
    s = sub.add_parser("search", help="find lemmas")
    s.add_argument("index")
    s.add_argument("--uses", nargs="+", default=[], metavar="NAME",
                   help="constants the statement must mention, e.g. Chebyshev.psi sqrt")
    s.add_argument("--text", help="regular expression on the statement")
    s.add_argument("--name", help="regular expression on the full name")
    s.add_argument("--kinds", default="theorem,refutation",
                   help=f"comma-separated subset of {','.join(KINDS)} (default theorem,refutation)")
    s.add_argument("--no-grh", action="store_true", help="skip modules whose import pulls in GRH Main/New")
    s.add_argument("--max-kb", type=float, help="skip imports that bring more than this many KB of source")
    s.add_argument("--unbounded", action="store_true", help="skip finite-range certificates")
    s.add_argument("--private", action="store_true", help="also list private lemmas (not importable)")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--json", action="store_true")
    c = sub.add_parser("canonical", help="every copy of one statement")
    c.add_argument("index")
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--name")
    g.add_argument("--statement")
    t = sub.add_parser("stats", help="summary of an index")
    t.add_argument("index")
    t.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.cmd == "build":
        root = Path(args.root)
        if not (root / "lean").is_dir():
            raise SystemExit(f"{root} has no lean/ directory; pass a goldbach-proofs checkout")
        index = build(root, commit=args.commit)
        save(index, args.out)
        pub = sum(1 for d in index["decls"] if not d["private"])
        print(f"indexed {len(index['modules'])} modules, {pub} public and "
              f"{len(index['decls']) - pub} private theorems at {index['commit']} into {args.out}")
        return 0
    index = load(args.index)
    if args.cmd == "search":
        kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip())
        bad = set(kinds) - set(KINDS)
        if bad:
            raise SystemExit(f"unknown kinds: {', '.join(sorted(bad))}")
        hits = search(index, uses=args.uses, text=args.text, name=args.name, kinds=kinds,
                      no_grh=args.no_grh, max_kb=args.max_kb, unbounded=args.unbounded,
                      include_private=args.private)
        if args.json:
            mods = index["modules"]
            print(json.dumps([{**d, "module": mods[d["module"]]["name"],
                               "permalink": permalink(index, mods[d["module"]], d["line"])}
                              for d in hits[:args.limit]], ensure_ascii=False, indent=1))
        else:
            print(f"{len(hits)} matches" + (f"; showing {args.limit}" if len(hits) > args.limit else ""))
            for d in hits[:args.limit]:
                print("\n" + describe(index, d))
        return 0
    if args.cmd == "canonical":
        copies = canonical(index, name=args.name, statement=args.statement)
        if not copies:
            print("no declaration with that name or statement")
            return 1
        print(f"{len(copies)} copies in {len({d['module'] for d in copies})} modules")
        for d in copies:
            print("\n" + describe(index, d))
        return 0
    st = stats(index)
    if args.json:
        print(json.dumps(st, ensure_ascii=False, indent=1))
        return 0
    print(f"commit {st['commit']}: {st['modules']} modules, {st['public']} public and {st['private']} private theorems")
    print(f"public kinds: {st['kinds']}; assume RH/GRH: {st['assume_rh_or_grh']}; "
          f"finite-range certificates: {st['finite_range']}; modules pulling GRH: {st['grh_modules']}")
    print("most imported modules:")
    for n, k in st["most_imported"]:
        print(f"  {k:5d}  {n}")
    print(f"statements proved in two or more modules: {st['reproved_statements']}; "
          f"of these, with an importable public copy outside GRH: {st['reproved_with_importable_public_copy']}")
    print("private lemmas re-proved most often (candidates to publish):")
    for n, name, s in st["publish_candidates"]:
        print(f"  {n:4d}  {name} :: {s}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:  # output piped into `head` and the like
        sys.stderr.close()
        sys.exit(0)
