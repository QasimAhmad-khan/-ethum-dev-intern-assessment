# AGENTS.md - rules for coding agents working in this repo

This repo is a technical assessment with four independent tasks, one folder each
(`task1/` .. `task4/`). Every task folder has its **own `AGENTS.md` with the full spec**
and **acceptance tests (`test_*.py`) that were written before the implementation**.
The tests are the contract. Your job is to write the implementation that makes them pass.

## Hard rules

1. **Never edit, delete, skip, xfail or weaken an existing test.** If you believe a test
   is wrong, stop and say so in your reply, quoting the test. You may *add* tests.
2. **Python 3.11+.** Standard library first. The only third-party packages allowed are the
   ones in `requirements.txt`. Do not add dependencies.
3. **Only touch the files the task spec lists.** Do not edit `.github/`, `pyproject.toml`,
   `requirements.txt` or another task's folder unless the prompt explicitly says so.
4. **Done means green:** all of these pass from the repo root before you finish:
   ```
   ruff check .
   ruff format --check .
   pytest
   ```
5. **Follow the spec's function names and signatures exactly.** Hidden tests will import them.

## Code quality bar

The candidate must be able to explain every line in a live call, so write code a reviewer
can read top to bottom once and understand.

- Module docstring at the top of every source file: what the module does and the approach
  (and time/space complexity for algorithms).
- Type hints on every function signature. Short Google-style docstrings on public functions
  (`Args:` / `Returns:` / `Raises:` only when they add information).
- Comments explain **why**, never **what**. No commented-out code, no `print` debugging,
  no dead code, no TODOs.
- Constants in `UPPER_CASE` at the top of the module. No magic numbers in logic.
- Small functions with names that read as English. Prefer plain functions and dicts; add a
  class only when it holds state or the spec asks for one.
- No speculative features, no abstractions with a single implementation, no config for
  values that never change. The simplest code that meets the spec wins.
- Catch specific exceptions only. Never a bare `except:` or a silent `except Exception: pass`.
  The one exception: the top of a long-lived loop (the Task 4 worker) may catch `Exception`,
  with `logger.exception` and a comment, so one bad iteration cannot stop the service.
- ASCII only in `.py` files (ruff flags look-alike unicode such as en dashes).
- If you take a deliberate shortcut with a known limit, mark it with a one-line comment:
  `# ponytail: <the limit>, <what to do when it matters>`.

## Commits

- Small and focused: one logical change per commit. Several commits per task is expected.
- Conventional Commits, imperative mood, scope = task folder:
  `feat(task1): rebuild word from successor rules`, `fix(task3): keep newest non-empty field`,
  `test(task2): add randomized check against brute force`, `docs: explain multi-server limiter`.

## Setup

```
python -m venv .venv
.venv\Scripts\activate          # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
pytest                          # all tasks
pytest task2                    # one task
```

## Reply format when you finish

1. Approach in 3-5 sentences (and time/space complexity for Tasks 1-2).
2. Files changed.
3. Output of `ruff check .`, `ruff format --check .` and `pytest`.
4. Anything in the spec you think is ambiguous or wrong.
