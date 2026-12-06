# When a skill compiles into a macro

Read from `backend/aethel/runtime/macro.py`, `backend/aethel/runtime/reflect.py` (`maybe_compile`) and
`backend/aethel/memory/rsm.py` (`record_structure`). Nothing here was changed; this documents what the code does.

## Compile trigger

After every task that ends in state `done` and has a target skill (the one System 1 chose, or on a first run the one the
task just taught, so that first run counts as run 1), `maybe_compile` runs. Runs that replayed a macro go through
`repair` instead and never count:

1. `structure(steps)` hashes the run's *replayable* steps. A step is replayable if it succeeded, its tool name starts
   with `win_` or `browser_`, and it is not a pure observation (`win_snapshot`, `browser_snapshot`,
   `browser_wait_for`, screenshots, tab listing, ...). Each step contributes `tool | element role | element name`.
   Arguments (typed text, URLs, key names, wait durations, coordinates) and the element's window are **not** part of the hash.
2. The hash is appended to the skill's `recent_structures`, which keeps only the **last 3** entries.
3. The skill compiles when `len(recent) >= 3`, all 3 hashes are **equal**, and the skill has no macro yet
   (`macro == "none"`).

So the answer to "does it need identical step sequences?" is yes, with these precise limits:

- **Same ordered list** of acting steps with the same tool and the same target element role+name. Reordering,
  adding or dropping an acting step changes the hash and blocks compilation.
- **Not** required to be identical in typed text, URL, scroll amounts, window title, or on-screen coordinates, so
  "play jazz" and "play blues" count as the same structure.
- **Observation-only differences are ignored** (extra `win_snapshot`, `win_wait_for`, `browser_snapshot`, screenshots; a plain `win_wait` is not on that list and does count).
- It is a **sliding window of the last 3 successful runs**, not "3 in a row ever": one different run is pushed out
  after 3 more successes. Runs that don't end in `done` never reach `maybe_compile`, so they neither count nor reset the window.
- A run with no replayable steps (pure file/Office tool runs) yields an empty key and is skipped entirely, so
  skills built only from `fs_*` or Office tools never compile.

## Compile can still refuse (`compile_macro` returns `None`)

The skill stays uncompiled, and the next successful run tries again (the three structures are still equal). It
refuses when:

- the run used `browser_fill_form` (treated as data entry);
- a click or typed-into step has no recorded target element (it could not be found again by name);
- any `browser_navigate` URL contains a newline;
- any typed text is longer than 40 characters after parameter substitution, or multi-line (treated as generated
  content such as an essay);
- there are no steps left to replay.

Typed text or URL fragments that come from the goal become parameters (`{p1}`), found by matching goal words that are
not in the skill's title, intent or apps and that appear in what was typed.

## After compiling

- Replay only happens when a new goal fits the stored template (`bind`); otherwise the task is planned normally.
- If replay drifts and the LLM finishes the job, the macro is rebuilt from that run (`repair`). Two failed repairs in
  a row mark the macro `broken`, and the skill goes back to LLM-guided runs.

## Not verified here

Whether real-world runs of the same job actually produce identical structures often enough to compile is not
measured; see `scripts/eval_macro.py` and `docs/EVAL.md` for what is and is not measured.
