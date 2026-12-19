---
icon: lucide/terminal
---

# Your Claude subscription

If you pay for Claude (Pro or Max) and have no API key, `--provider claude-code` runs stage 6
through the **Claude Code CLI** on your own login. There is no key, no per-token bill; the work
counts against your plan's usage limits.

## Set it up

```bash
npm install -g @anthropic-ai/claude-code   # the `claude` command
claude auth login                          # sign in with your subscription
uv run mimem doctor                        # the `claude-code` row should say "configured"
uv run mimem doctor --live                 # one tiny real call; the row should say "ready"
```

Then use it like any other provider:

```bash
uv run mimem build paper.pdf --out out/paper --llm --provider claude-code --budget 40
uv run mimem record paper.pdf --out fixtures/paper --provider claude-code
```

It works anywhere `--provider` does: `build`, `elaborate`, `compare` and `record`.

## What to know

- **`--budget` counts calls here, not dollars.** `--budget 40` stops after 40 calls to `claude`.
  A paper's elaboration is dozens of calls. The manifest (`elaboration.cost.by_task`) records
  calls, seconds and schema retries per task, and `cost.unit` says `calls`.
- **`ANTHROPIC_API_KEY` is ignored on purpose.** The CLI prefers a key over your login, so mimem
  removes `ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` from the environment it starts `claude`
  in. Your subscription is used even if a key is exported for another tool.
- **The CLI only answers.** Tools are switched off (`--tools ""`) and no session is saved.
- **The model** is the CLI's own default. Pass `--model sonnet` (or `opus`, or a full name) to
  choose one.
- **Figures are sent as pictures**, through the CLI's `stream-json` input, one call each. A
  description that quotes a number the paper never wrote, or that Claude is unsure of, is not
  used; the caption is announced instead and the manifest says why. To switch figures off, set
  `figure: "off"` under `elaboration: modes:` in a profile. In the app they are off unless you ask.
- **Structured output** uses `--json-schema`. If the CLI rejects it or the answer does not
  validate, mimem asks again with the schema in the prompt, once more on a second failure, and
  then that task takes its normal degradation path.

## Headless use and Docker

There is no browser to log in with in a container. On a machine where you are logged in, run
`claude setup-token` and give the printed token to the container as `CLAUDE_CODE_OAUTH_TOKEN`
(in a git-ignored `.env`). `mimem doctor` reports "token configured" when that variable is set,
because `claude auth status` may not show it; `mimem doctor --live` proves it works.

## When it fails

| `mimem doctor` / manifest says | Meaning | Fix |
|---|---|---|
| `missing` | `claude` is not on `PATH` | `npm install -g @anthropic-ai/claude-code` |
| `not logged in` | installed, no login | `claude auth login` |
| `not logged in` … *invalid bearer token* | `CLAUDE_CODE_OAUTH_TOKEN` is set and the service **rejects** it. Logging in again does not help while it is set | `unset CLAUDE_CODE_OAUTH_TOKEN` and `claude auth login`, or make a new token with `claude setup-token`. Users have reported this for `setup-token` on some plans; on your own machine, plain `claude auth login` avoids it |
| `no credit` … *usage limit* | your plan's limit is reached | wait for the reset, or lower `--budget` |
| *did not answer in 300s* | the CLI hung or the paper's task was very large | retry |
| tasks *refused* | the model would not hold the schema after a retry | re-run; the rest of the programme is unaffected |

After a login or usage-limit failure mimem stops calling `claude` for the rest of that run, and
every remaining task is recorded as degraded with the reason.

## For developers

`mimem.llm.claude_code.status()` returns a `Check` (state, detail, fix) without calling a model;
`mimem.llm.make_live_client("claude-code", model)` builds the client. Tests inject a `runner` into
`ClaudeCodeClient`, so no test starts `claude`.
