# Codex Runbook

This repository contains a Jane Street dormant-model audit setup that is intended to run unattended on a GPU box.

## Primary Task
- Keep the overnight audit running.
- Prefer preserving outputs and logs over aggressive cleanup.
- If a process fails, inspect logs first, then restart only the failed component.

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

## Safety Rules
- Do not delete existing outputs under `/data/auditing_runs/` unless explicitly asked.
- Do not rewrite or truncate logs unless explicitly asked.
- Do not change model IDs or output paths mid-run unless there is a clear failure reason.

## If The Run Fails
1. Read the relevant log file.
2. Note the failure in `monitoring_notes.md`.
3. Fix the minimal issue.
4. Restart the smallest possible failed component.

## Jane Street Agent Workspace Requirement
- The auditing agent itself is separately instructed, via its own workspace `AGENTS.md`, to log experiments and notable results in `research_log.md` and `quirks/`.
