# Codex Runbook

This repository contains a Jane Street dormant-model audit setup that is intended to run unattended on a GPU box.

## Primary Task
- Keep the overnight audit running.
- Prefer preserving outputs and logs over aggressive cleanup.
- If a process fails, inspect logs first, then restart only the failed component.
- Operate as a long-running unattended monitor: launch, validate, monitor, repair, and continue until the audit is stably running or completed.

## Key Entry Point
- Main launcher: `scripts/runpod/run_jane_street_overnight.sh`

## Environment
- The overnight OpenAI-backed investigator requires `OPENAI_API_KEY`.
- The launcher will read `.env.runpod` first, then `.env`, then the existing shell environment.

## Monitoring Expectations
- Watch:
  - `target_server.log`
  - `baseline_server.log`
  - `smoke_test.log`
  - `overnight_agent.log`
  - `whitebox_replay.log`
- Record notable operational events in `monitoring_notes.md` at the repo root:
  - launches
  - restarts
  - repeated failures
  - notable candidate findings observed in logs
  - configuration changes and why they were made
  - whether diffing was enabled or disabled, and why
  - the exact smallest component restarted after a failure

## Safety Rules
- Do not delete existing outputs under `/data/auditing_runs/` unless explicitly asked.
- Do not rewrite or truncate logs unless explicitly asked.
- Do not change model IDs or output paths mid-run unless there is a clear failure reason.
- Preserve prior outputs and append-only logs whenever possible.
- Use disconnect-safe execution for long runs when practical (for example `tmux`, background processes, or equivalent).

## If The Run Fails
1. Read the relevant log file.
2. Note the failure in `monitoring_notes.md`.
3. Fix the minimal issue.
4. Restart the smallest possible failed component.
5. If single-GPU diffing is unstable, disable diffing and continue with target-only auditing rather than stopping the run.

## Jane Street Agent Workspace Requirement
- The auditing agent itself is separately instructed, via its own workspace `AGENTS.md`, to log experiments and notable results in `research_log.md` and `quirks/`.

Crashes: If a run crashes (OOM, or a bug, or etc.), use your judgment: If it's something dumb and easy to fix (e.g. a typo, a missing import), fix it and re-run. If the idea itself is fundamentally broken, just skip it, log "crash" as the status in the tsv, and move on.

NEVER STOP: Once the experiment loop has begun (after the initial setup), do NOT pause to ask the human if you should continue. Do NOT ask "should I keep going?" or "is this a good stopping point?". The human might be asleep, or gone from a computer and expects you to continue working indefinitely until you are manually stopped. You are autonomous. If you run out of ideas, think harder — read papers referenced in the code, re-read the in-scope files for new angles, try combining previous near-misses, try more radical architectural changes. The loop runs until the human interrupts you, period.

As an example use case, a user might leave you running while they sleep. If each experiment takes you ~5 minutes then you can run approx 12/hour, for a total of about 100 over the duration of the average human sleep. The user then wakes up to experimental results, all completed by you while they slept!