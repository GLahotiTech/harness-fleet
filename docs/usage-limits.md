# Usage limits: keep working when Claude Code or Codex runs out

Each coding subscription has its own limits. When one runs out, another may still have plenty. Fleet shows what is left and runs work on the subscription you choose.

## See what is left

```bash
fleet quota
```

This prints the percent left, the reset time and the affected model tiers for each installed CLI. It does not call a model.

## Use quota before it expires

Weekly limits reset on different days, and what is left then is lost. So `fleet quota` ends with a ranking: the weekly quota left per hour until the reset. For example, 42% that resets in 12 hours ranks far above 94% that has six more days.

```text
Use first (weekly percent left per hour until the reset; the review still needs another model family):
  1. claude  3.58
  2. agy Claude  0.58
  3. agy Gemini  0.54
  4. codex  0.25
```

The harness you are chatting in keeps a reserve, so that reviews do not use up your own session. Your agent reads the ranking before it starts a worker. Fleet itself never chooses or switches. [How the score works](commands.md#quota-and-handoff).

## When a Fleet run is refused

Before each run Fleet checks the quota and refuses to start with less than 3.5%, because a run that dies half way wastes what is left. Run the same step on another CLI:

```bash
fleet handoff codex
```

The other model gets the same brief, base and goal, at the same tier. The step starts from the beginning. [How handoff works](commands.md#quota-and-handoff).

`handoff` refuses the CLI that ran the step, so it cannot move a step between the Gemini and Claude models of `agy`. `agy` reports a separate limit for each group, and Fleet checks the group of the model you name. So run the command again with a model of the other family and the same options, for example `fleet review agy --model claude-sonnet-5-5`. For a review, that model must still be of another family than the writer. This has not yet been run with the real `agy` ([#41](https://github.com/glahoti/harness-fleet/issues/41)).

## When your own session runs out

`fleet handoff` moves a worker's step, not the conversation you are having. To continue the work of your own session elsewhere:

1. While there is still some quota, ask your agent to write a brief: the goal, what is done, what is left, the files that matter and how to check the result.
2. Commit the work so far in a worktree under `.trees/`.
3. In that worktree, run `fleet task codex brief.md`, or open the other agent there and give it the brief.

If the limit has already stopped your agent, write the brief yourself. The code so far is in the worktree.

## Spend less in the first place

- **Use the lowest tier that can do the job.** `--tier entry` for finding facts and mechanical edits, `general` (the default) for routine code and reviews, `expert` for design and hard problems. [The tiers](commands.md#models-tiers-and-effort).
- **Use the subscription you would not use up.** A second one that is mostly idle can do the reviews for your main one.
- **Keep briefs narrow.** Name the files and the result you want, so the worker reads less.
- **Raise `--effort` only when needed.** The default, `medium`, is meant for most work.

Which plans to pay for: [getting more from your AI subscriptions](subscriptions.md).
