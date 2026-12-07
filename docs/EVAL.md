# Evaluation

Everything below was run on 2026-12-07 on a Windows PC, CPU only, and every number is copied from the command output.
Nothing here was measured on real users, a real desktop or a real LLM provider.

## 1. Act-vs-chat classifier (System 1, `scripts/eval_s1_intent.py`)

What it is: Laya, a small local ONNX model (`receptron/laya-onnx`, revision `68f27df`), is asked one yes/no question about
each chat message, "does this want a task done on the computer?", and the answer is thresholded (`intent_threshold`,
default 0.5). It is a **binary act-vs-chat classifier**. It is not an intent router: it does not pick between tools,
skills or tasks. A second, separate yes/no question decides "stop the running task" (section 1.4).

How it was run: `py -3.11 scripts/eval_s1_intent.py` with `AETHEL_LAYA_DIR` pointing at the already-downloaded model.
Run twice (the second run added the confusion matrix to the script); the metrics were identical both times. Speed:
3405 ms and 2153 ms per message on the two runs (both questions per message; this PC was busy with other jobs).

### 1.1 Data and split

- File: `backend/aethel/eval/s1_intent.jsonl`, 56 rows: 25 `chat`, 23 `task`, 8 `stop_task`.
- The act question uses the 48 rows that are not `stop_task` (25 chat, 23 task).
- Split: even-indexed rows are the dev half (24 rows: 12 chat, 12 task), odd-indexed rows are the held-out half
  (24 rows: 13 chat, 11 task). The threshold was picked on dev (lowest threshold with dev precision 1.0 and recall
  >= 0.5): it picked 0.5, which was already the default. No model training or tuning happened; only the threshold
  was chosen on dev.
- The rows were written by the project author, not drawn from real usage, so this is not a sample of real traffic.

### 1.2 Held-out result (24 rows, threshold 0.5)

|                | predicted act | predicted chat |
|----------------|---------------|----------------|
| **truly task** | 10 (TP)       | 1 (FN)         |
| **truly chat** | 1 (FP)        | 12 (TN)        |

- precision 10/11 = 0.91, recall 10/11 = 0.91, accuracy 22/24 = 0.92.
- 95% Wilson interval on accuracy: 0.74 to 0.98. On precision: 0.62 to 0.98. With 24 rows, one flipped
  answer moves accuracy by 4 points, so treat "0.91 / 0.91" as roughly "right about nine times in ten", not a
  tight estimate.
- Calibration: ECE 0.114 over all 48 rows.

### 1.3 Trivial baselines (same held-out rows)

| Baseline | Accuracy |
|----------|----------|
| always "chat" | 13/24 = 0.54 |
| always "act" | 11/24 = 0.46 |
| classifier at 0.5 | 22/24 = 0.92 |

A rule-based or keyword baseline was not run. All 48 rows at threshold 0.5 (in-sample, because the threshold is the
default): TP 21, FP 1, FN 2, TN 24.

### 1.4 The stop question is much weaker at the dev-chosen threshold

The same script also evaluates "stop the running task" (56 rows, 8 positives, dev/held-out halves of 28).
The threshold chosen on dev (0.6) gave **held-out precision 0.40, recall 1.00** (10 fired, 4 true). The configured
`stop_threshold` of 0.9 gives precision 1.00, recall 0.875 on all 56 rows, but that value was set with these rows in
view, so it is in-sample and optimistic. The "always chat" baseline on the held-out half is 0.86 accuracy
(4 positives of 28), so accuracy alone says little here.

### 1.5 Limits

- 48 rows (24 held out) cannot support claims beyond "works on this small set".
- English only, short messages, author-written.
- The skill-selection and other `eval_s1_*` harnesses were not re-run for this document.

## 2. Macro replay vs a normal run (`scripts/eval_macro.py`)

What it is: both runs go through the real `TaskEngine`, with a **scripted mock LLM** and **fake desktop tools** (the
same fakes the unit tests use). It shows the engine's call pattern, not real-world speedups.

Task: "play jazz piano on YouTube in Firefox" (open app, type a search, click a result: 3 acting steps).
Command: `py -3.11 scripts/eval_macro.py --runs 5 --llm-latency 1.0`. Medians of 5 runs:

| | normal run | replayed macro |
|---|---|---|
| LLM calls | 6 | 1 (the reflection after the task) |
| est. input tokens (chars / 4) | 2778 | 520 |
| est. output tokens (chars / 4) | 250 | 27 |
| wall-clock, simulated 1.0 s per LLM call | 6.11 s | 1.05 s |
| acting tool calls | 3 | 3 |
| steps decided by the macro | 0 of 3 | 3 of 3 |

With `--llm-latency 0` (engine and fake-tool overhead only) the same runs took 0.02 s (normal) and 0.04 s (replay):
replay is not faster in itself, it is cheaper because it skips model calls. The latency rows above are therefore
`calls x the 1.0 s I chose`, not a measured model latency.

Caveats, stated plainly:
- The "normal" run is a perfectly behaved script of 6 turns (plan, 3 steps, finish, reflection). A real model may
  take more turns, make mistakes or need retries, and may use more or fewer tokens.
- Tokens are a characters/4 estimate, not a tokenizer count.
- Grounding runs against a fixed fake screen where the elements are present; real screens drift (the engine hands
  over to the LLM when that happens; that path is covered by unit tests, not by this script).
- Success rates of macros on real tasks were not measured.

When a skill becomes a macro is documented in `docs/MACROS.md`.

## 3. Test suites

- Backend: `pytest --collect-only` collects 981 tests; the full run gave 978 passed, 3 skipped (7 min 2 s).
- Frontend: `pnpm test` (vitest): 31 files, 179 tests passed.
- `ruff check .` (rules E9 and F): all checks passed.

## Not run

Other harnesses (`eval_s1_skill.py`, `eval_s1_fact.py`, `eval_s1_eot.py`, `eval_s1_judge.py`, `eval_extract.py`,
`eval_episodic.py`, `eval_identity.py`, `eval_voice.py`, `eval_tokens.py`) were not run: several call paid providers
or need other models.
