# `invar` - AI-Assisted Formal Verification for Critical Python Logic

**`invar`** is a Python CLI tool for **vericoding**: mathematically verifying critical business, security, and financial functions across their *entire* valid input domain rather than relying solely on sample unit tests.

Instead of checking five hand-picked examples, `invar` uses **Gemini** (`google-genai`) to translate your Python function and plain-English invariants into exact symbolic arithmetic for **Z3** (`z3-solver`), executes Z3 in a sandboxed subprocess, validates every counterexample against your **real Python function** to eliminate translation drift, and automatically exports a failing **`pytest`** unit test whenever a bug is discovered.

---

## How the Verification Loop Works

1. **Ingest (`parser.py`)**: Uses Python's `ast` module to extract the function source, type annotations, `Preconditions:`, and `Invariants:` (from docstrings or a `--spec` YAML file).
2. **Formalize (`translator.py`)**: Calls the Gemini API (`gemini-4-neon` by default) with Structured Outputs to produce a self-contained Z3 script using exact `z3.Int`, `z3.Real`, and `z3.Bool` math (never imprecise IEEE-754 floats) plus a Python invariant check expression.
3. **Verify (`runner.py` & `backends/z3_backend.py`)**: Enforces an AST import/builtin security gate (`z3`, `json`, `fractions` only), runs Z3 in an isolated subprocess with a strict timeout and scrubbed environment, and solves `Preconditions AND Not(Invariants)`:
   - `unsat` -> **`PROVED`** (no counterexample exists anywhere in the domain).
   - `sat` -> **`DISPROVED`** (returns the exact breaking input values).
4. **Self-Heal & Sanity Check (`engine.py`)**: Retries up to 4 attempts if Z3 fails or if the real Python function disagrees with Z3 (translation drift). Only bugs confirmed on the real Python function are reported as `DISPROVED`.
5. **Export (`exporter.py`)**: Generates a runnable, failing `pytest` test case reproducing the bug against your actual Python function.

---

## Quickstart

```bash
cd invar
uv venv
uv pip install -e ".[dev]"
cp .env.example .env
# Add your GEMINI_API_KEY to .env (note: Free Tier keys work cleanly with INVAR_MODEL=gemini-3.5-flash-lite)
```

Run `invar` on any of the bundled universal demos:

```bash
# 1. Global SaaS billing (proration + coupon stacking + tier cliff)
uv run invar check examples/saas_billing.py --show-proof --export-pytest

# 2. Multi-tenant IAM / RBAC policy checker
uv run invar check examples/rbac_policy.py --show-proof --export-pytest

# 3. FinTech / DeFi vault ledger settlement
uv run invar check examples/vault_ledger.py --show-proof --export-pytest
```

Run the auto-generated counterexample test suite:

```bash
uv run pytest tests/test_invar_counterexamples.py
```

### CLI Options

```text
invar check <file.py> [OPTIONS]
  --func, -f          Verify a specific function name (default: all functions with Invariants:)
  --spec, -s          Optional YAML file containing preconditions and invariants
  --model, -m         Gemini model ID (default: gemini-4-neon)
  --backend, -b       Formal verifier backend: z3 (v1) or lean (v2 stub)
  --export-pytest     Save failing counterexamples as pytest tests
  --export-path, -o   Destination pytest file (default: tests/test_invar_counterexamples.py)
  --show-proof        Print the generated Z3 verification script
  --timeout           Subprocess timeout in seconds (default: 15.0)
  --max-retries       Self-healing retry budget (default: 4)
```

Exit codes are CI-friendly: `0` when all checked functions are `PROVED`, `1` when any invariant is `DISPROVED`, and `2` on invalid input or execution errors.

---

## Bundled Universal Demos

Every bundled example passes standard happy-path unit tests (`tests/test_examples_happy_path.py`) yet contains a real edge-case bug caught by Z3:

1. **`examples/saas_billing.py`**: Tiered seat pricing + mid-cycle proration + stacked percentage discounts + flat loyalty credits. Z3 finds both a tier boundary drop (more seats cost less) and a negative invoice combination.
2. **`examples/rbac_policy.py`**: Multi-tenant access control (`can_access_document`). Z3 catches a cross-tenant role-inheritance/share bug leaking private documents across tenants.
3. **`examples/vault_ledger.py`**: Multi-party vault withdrawal with fee split. Z3 catches both a negative vault balance exploit and a rounding leak violating balance conservation.

---

## Architecture & v2 Roadmap

`src/invar/backends/base.py` defines an abstract `VerifierBackend` Strategy interface:
- `Z3Backend` (`backends/z3_backend.py`): v1 SMT solver implementation.
- `LeanBackend` (`backends/lean_backend.py`): Stubbed interface reserved for v2 Lean 4 proofs over recursive state machines and nonlinear bounds.

See [`.github/workflows/invar.yml`](.github/workflows/invar.yml) for the repository CI workflow (`pytest` on pushes/PRs, plus manual `workflow_dispatch` for live Gemini runs). To gate your own repository PRs with `invar`:

```yaml
- name: Verify critical invariants
  env:
    GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
  run: invar check src/billing.py --show-proof
```
