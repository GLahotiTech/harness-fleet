# Codex plugin for Claude Code, Antigravity plugins and Harness Fleet compared

Several free tools let one AI coding agent ask another for a review or hand it work. This page says which one fits which need, and when [Harness Fleet](../README.md) is the wrong choice. We make Fleet. We read the other projects' READMEs on 2026-12-20 and did not run them, so check their pages before you decide.

## Which one should I use?

| You want | Look at |
| --- | --- |
| To stay in Claude Code and have Codex review or take over work | [Codex plugin for Claude Code](https://github.com/openai/codex-plugin-cc), made by OpenAI |
| To stay in Codex and have Claude review or take over work | [cc-plugin-codex](https://github.com/sendbird/cc-plugin-codex) |
| Claude Code to give work to Gemini through Antigravity | [Antigravity for Claude Code](https://github.com/yuting0624/antigravity-for-claude-code) |
| Many providers on one question, with a check where they disagree | [Claude Octopus](https://github.com/nyldn/claude-octopus) |
| A second opinion on code or a plan, on macOS or Linux | [Ask LLM](https://github.com/Lykhoyda/ask-llm) or [consult-llm](https://github.com/raine/consult-llm) |
| Claude Code, Codex and Antigravity to review each other and do tasks for each other, in a sandbox, with one setup for all three | Harness Fleet, on Ubuntu 26.04. Its Antigravity part is [not yet checked with the real `agy`](https://github.com/glahoti/harness-fleet/issues/41) |

## When is Fleet the wrong choice?

- You use macOS or Windows. Fleet runs only on Ubuntu 26.04.
- You want to pay with API keys. Fleet uses [your CLI logins](faq.md#can-i-use-my-claude-chatgpt-and-google-subscriptions-or-do-i-need-api-keys) only.
- You want to move your conversation to another agent. The Codex plugin has `/codex:transfer` for that, and cc-plugin-codex has `$cc:transfer` for the other direction. `fleet handoff` repeats a Fleet step and does not move a chat.
- You only want Codex to review what Claude Code wrote. OpenAI's plugin installs [from inside Claude Code](https://github.com/openai/codex-plugin-cc#install) and adds no files to your project.

## What does Fleet do?

- **It works from any of the three.** You can start in Claude Code, Codex or Antigravity, or type the command yourself. `fleet init` sets up a project once for all of them.
- **It runs the other agent on a copy.** The worker is in a bubblewrap sandbox without your home directory. The network stays open. [What a worker can see](safety.md).
- **It checks a patch before it lands.** A task that writes returns a patch. Fleet refuses [the whole patch](safety.md#what-happens-to-a-patch) if it touches certain paths or file types. Otherwise it applies it, uncommitted, to a worktree. It does not judge whether the code is right.
- **It looks at your quota first.** `fleet quota` shows what is left on all three, and Fleet refuses a run when a CLI reports that almost none is left. If it cannot read the quota, the run goes on. [Usage limits](usage-limits.md).

Fleet is young and has no tagged release.

## Can I use Fleet together with a plugin?

Nothing in Fleet forbids it, but we have not tested the combinations. Where they use the same subscriptions, they share the quota.

## Does a review by another model help?

Sometimes. [The research is mixed](cross-model-review.md#what-research-shows), and this holds for every tool on this page.

Is something here wrong or out of date? [Open an issue](https://github.com/glahoti/harness-fleet/issues).
