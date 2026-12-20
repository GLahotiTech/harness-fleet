# Go-to-market and discovery plan

A proposal for [#70](https://github.com/glahoti/harness-fleet/issues/70): people and AI assistants that look for a tool like the [Codex plugin for Claude Code](https://github.com/openai/codex-plugin-cc) should also find Harness Fleet. Researched on 2026-12-20. Except for the items marked **done here**, nothing below exists yet.

## In short

1. Fleet did not show up in any search we tried. The repository was three days old, so that was to be expected. We think age alone will not fix it, and that it needs three things: a description that names the products, pages that search engines can tell apart, and other sites that mention it.
2. Do not compete for "Codex review in Claude Code". OpenAI's own plugin has 36,000 stars and answers it. Aim at questions where we saw no clear answer.
3. Make Fleet ready before telling people about it. A launch gets one first look.
4. Ubuntu 26.04 only is the largest limit on reach. The plan works inside it and says so openly.

## Where we are

**It did not appear.** On 2026-12-20 we ran 11 questions that a user might ask, and the project's name, through the web search tool of Claude Code (US results). Fleet was in none of the 12 answers.

| # | Exact query | What the answer named |
| --- | --- | --- |
| 1 | use Codex to review Claude Code changes tool | Codex plugin, hooks, skills |
| 2 | cross-model code review Claude Code Codex Antigravity CLI open source tool | codex-claude-bridge, nitpicker, ask-llm, rocket-review |
| 3 | use Antigravity from Claude Code plugin second opinion | antigravity-for-claude-code and four others |
| 4 | alternative to codex-plugin-cc review Claude Code with Codex and Gemini | A Gemini plugin, and "no single established tool" for both |
| 5 | how to get a second opinion from another AI model on code Claude Code wrote | Blog posts, 2ndOpinion |
| 6 | let Claude Code and Codex review each other's code subscription no API key Linux sandbox | Codex plugin, cc-plugin-codex |
| 7 | have another AI critique my implementation plan before coding Claude Code Codex plan review tool | PlanCollab, codex-reviewer, codex-review |
| 8 | Claude Code hit usage limit continue work with Codex or Antigravity handoff tool | Blog posts, LegCLI, ai-handoff |
| 9 | check remaining quota Claude Code Codex Antigravity one command CLI | quota-axi, cq, ai-limits |
| 10 | run Claude Code and Codex headless in bubblewrap sandbox git worktree Linux tool | ai-jail, cco, Sandcastle |
| 11 | one Google AI Pro subscription Antigravity Claude review Gemini code different model | No tool, and sources that contradict each other |
| Name | "harness-fleet" OR "Harness Fleet" Claude Code Codex Antigravity github | Other projects with similar names |

This is one tool on one day. We did not test Google AI Mode, ChatGPT, Claude, Perplexity or Gemini themselves: that is [the first step of measuring](#measure).

**Likely causes.** These are observations that fit, not a proven diagnosis:

- **It is new, and its address has just changed.** The repository was created on 2026-12-17, and the GitHub account was renamed shortly before this research ([#90](https://github.com/glahoti/harness-fleet/issues/90)). This may explain most of the result by itself. So treat the searches as a starting point, and repeat them before you conclude that something is wrong.
- **The repository is indexed there, and we did not see the guides.** A search limited to our repository returned its home page and nine issues, and none of the guides in `docs/`. GitHub's [robots.txt](https://github.com/robots.txt) does not block them, so they may only be too new.
- **The guides look alike.** On GitHub every guide has the title `harness-fleet/docs/<file>.md at main` and the repository's description. We cannot change either there.
- **The repository does not say what it is.** It has no topics and no website, and its description, "Your AI coding harnesses as one team, checking each other's work", names no product that people search for.
- **We found no mention of it elsewhere.** It has 1 star. GitHub counted 2 unique visitors up to 2026-12-18. The 49 unique cloners probably include our own CI, so do not count them as users.

## Who it is for

**First: a developer on Ubuntu who already pays for two of Claude, ChatGPT and Google AI**, uses their coding agents daily, and does not trust an agent to review its own work. They need no new account, and they feel the problem already.

Next: a developer with one Google AI Pro plan who wants a second model family without a second plan. This waits for [#41](https://github.com/glahoti/harness-fleet/issues/41).

Not now: macOS and Windows users, teams that pay by API key, and companies that need support.

## What we say

> Harness Fleet lets Claude Code, Codex and Antigravity review each other's code and do tasks for each other, in a sandbox, on the subscriptions you already have.

Three points, in this order: it works from any of the three agents; the other agent works on a copy and its patch is checked; it shows the quota of all three. Say "AI coding agents" in public text, because "harness" is our word and also a company's name.

Do not claim that another model reviews better ([the research is mixed](cross-model-review.md#what-research-shows)), that Fleet saves money, or that the sandbox makes untrusted code safe.

## Which questions to win

| Priority | Question | Why we can win | Page |
| --- | --- | --- | --- |
| 1 | What can I use instead of, or besides, the Codex plugin, for Gemini too? | Small tools exist, but the search we ran named no established one for both | [Comparison](alternatives.md), **done here** |
| 1 | Can one Google AI Pro plan review with two model families? | Sources contradict each other | [Subscriptions](subscriptions.md), after #41 |
| 2 | How do Claude Code and Codex review each other? | We have first-hand results | [Cross-model review](cross-model-review.md) and the results page below |
| 2 | My limit is reached, what now? | Answers are blog posts and small tools | [Usage limits](usage-limits.md) |
| 3 | Plan critique, quota, sandbox | Many small tools | Keep the pages we have |

## What actually works for AI search

- Google says its AI answers use [the normal search index and ranking](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide). It says it ignores `llms.txt`, needs no special markup, and that seeking inauthentic mentions does not help as much as it seems. So this plan has no `llms.txt`, no page per keyword and no bought or planted mentions.
- The same guide says that unique, first-hand content matters most in the long run. Our first-hand content is the record of what each model found in our own pull requests.
- Studies of what AI answers cite put [Reddit and YouTube high](https://searchengineland.com/ai-search-engines-cite-reddit-youtube-and-linkedin-most-study-473138), but [the results differ by product](https://www.conductor.com/academy/how-ai-citations-differ/) and come from companies that sell such analysis. It is a reason to take part in real discussions, not to flood them.

## The plan

Steps 1 to 4 and 6 to 7 go in this order. Step 5, the plugin, runs beside them and holds nothing up. Items marked **maintainer** need your account or your decision.

### 0. Record the baseline

**maintainer**, before this plan is merged: ask the 11 questions in the assistants, as described under [Measure](#measure). It cannot be done later.

### 1. Say what it is

- Comparison page, a plain first sentence in the README, and links between them: **done here**.
- Set the description and topics (**maintainer**):

  ```bash
  gh repo edit glahoti/harness-fleet \
    --description "Let Claude Code, Codex and Antigravity (experimental) review each other's code and do tasks for each other, in a sandbox, on the subscriptions you already have." \
    --add-topic claude-code --add-topic codex-cli --add-topic antigravity-cli --add-topic agy-cli \
    --add-topic ai-code-review --add-topic cross-model --add-topic second-opinion \
    --add-topic coding-agents --add-topic agent-orchestration --add-topic git-worktree --add-topic bubblewrap
  ```

  The small topics matter most: on 2026-12-20 `cross-model` had 47 repositories and `second-opinion` 96, while `claude-code` had over 150,000.
  Drop "(experimental)" when [#41](https://github.com/glahoti/harness-fleet/issues/41) is done.
- Protect the old address (**maintainer**). GitHub redirects the old repository links, but [anyone can claim the old account name](https://docs.github.com/en/account-and-profile/concepts/username-changes), and a repository with the same name there ends the redirect. That would be serious for an install command that people copied earlier. Our own links use the new name since #90. Change links you posted elsewhere, and consider registering the old name with a second account if GitHub's terms allow it for you.
- Keep the account and repository names from now on. Every link, listing and search result starts again with a new address.
- Add a social preview image in the repository settings (**maintainer**).

### 2. Give the guides their own site

Publish `README.md` and the user guides with GitHub Pages. Each guide then gets its own title, description and address, and we can use Google Search Console and Bing Webmaster Tools, which need a site that we control. Keep the Markdown in `docs/` as the only source, include a sitemap, and leave this plan and the roadmap out. Links such as `../README.md` must work in both places. Then set the site as the repository's website.

This is our best guess at a technical fix, not a certain one. It needs its own issue and design, which also cover how we prove ownership to the search consoles, which address is canonical, and how links are checked.

Four weeks after it is up, look at the index reports. If the guides are indexed, go on. If they are not, fix what the console reports before writing more pages. Either way the announcement does not wait for it.

### 3. Be ready for visitors

Some of this is in the [roadmap](plan.md#before-the-first-release) already. Do not announce before all of it is done:

- A tagged release with a changelog.
- A short demo: a request in a chat, the review, and the finding.
- One person outside the project installs Fleet on a clean Ubuntu 26.04 and gets a first review, without our help.
- Antigravity checked with the real `agy` ([#41](https://github.com/glahoti/harness-fleet/issues/41)), or taken out of the announcement.
- The vendors' terms checked again.

The roadmap also asks for API key support and smoke tests against pinned CLI versions before the first release. The announcement does not need them, so we suggest moving both behind the release ([decision 5](#decisions-for-the-maintainer)).

### 4. Publish what we know

One page with the results from our own pull requests: which model wrote the change, which one reviewed it, what it found, what was confirmed and what was wrong. Count every review, also those that found nothing. Nobody else can write this page, and it gives others a reason to link to us.

### 5. Go where people install such tools

Most tools in the comparison that work inside Claude Code install as plugins. So move the Claude Code plugin up from "Later" in the roadmap. Steps 6 and 7 do not wait for it.

- **Our own plugin marketplace first**, in this repository. It needs no approval. The plugin holds the skill and calls the installed `fleet`.
- **[Anthropic's directory](https://claude.com/docs/plugins/submit.md)** next (**maintainer**). A paid Claude plan can submit. Expect a closer look, because the skill runs a program that is installed separately.
- **[OpenAI's directory](https://developers.openai.com/plugins/deploy/submission.md)** last, and perhaps not at all (**maintainer**). It needs a verified identity and a privacy policy, takes no lifecycle hooks, and its [guidelines](https://developers.openai.com/plugins/plugin-guidelines.md) refuse unofficial connectors to other services and comparisons in the description.

### 6. Lists

| List | Its rule | When |
| --- | --- | --- |
| [awesome-agent-orchestrators](https://github.com/andyrewlee/awesome-agent-orchestrators) | 5 stars and recent commits | At 5 stars |
| [awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code) | 14 days since the first commit, or 100 stars. A person must fill in the web form | From 2026-12-31, better after the release |
| [awesome-codex-cli](https://github.com/RoggeOhta/awesome-codex-cli) | Real users or a clear unique value | After the release |
| [awesome-cli-coding-agents](https://github.com/bradAGI/awesome-cli-coding-agents) | Criteria in its README | After the release |

One entry per list. Read the rules again on the day.

### 7. Announce

All of this is for the **maintainer**, under their own name:

1. **Show HN**, once. [The rules](https://news.ycombinator.com/showhn.html): something people can run, no asking friends for votes. HN also asks for [no generated or AI-edited text](https://news.ycombinator.com/newsguidelines.html), so write the post and the answers yourself. Lead with a defect that one model missed and another found, and say "Ubuntu only" in the first lines.
2. **Reddit**, a few days later, with the results page and not a sales text: the communities for Claude Code, Codex and Antigravity. We found only second-hand accounts of their rules, so read each sidebar first.
3. **One article** on the maintainer's blog or dev.to about the results, which links to the site.
4. **Existing threads**, only where Fleet answers the question, and always with "I made this".

Be there to answer for the first two days. Turn every question that comes up twice into documentation.

## Measure

GitHub keeps traffic numbers for 14 days only, so write them down once a week, in a comment on the issue:

```bash
for part in views clones popular/referrers; do gh api "repos/glahoti/harness-fleet/traffic/$part"; done
gh repo view glahoti/harness-fleet --json stargazerCount,forkCount
```

Once a month, ask the 11 questions above in Google AI Mode, ChatGPT, Claude, Perplexity and Gemini, in a new session without history. Note for each whether Fleet is named, whether a page of ours is linked, and whether what it says is true. Answers vary, so ask each question once per assistant, and count Fleet as named only when it is in the answer itself. Skip an assistant you have no access to and write that down. One comment on the issue per round, with a line for each question:

```text
2026-12-21, signed out, country, assistant, query number: named yes/no, cited URL, correct yes/no, tools named
```

These targets are guesses to decide by, not forecasts:

| When | Enough to go on | Otherwise |
| --- | --- | --- |
| 4 weeks after the site is up | The guides are in Google's and Bing's index | Fix indexing before writing more |
| 4 weeks after the announcement | 5 people we do not know report a completed review, and 50 stars | Ask those who stopped why, before more promotion |
| 3 months after the announcement | Fleet is named for 3 of the 11 questions in at least 2 assistants | Look at which sources are cited, and choose other questions |

Fleet has no telemetry and this plan adds none, so completed reviews are known only from people who tell us. For that, add an "I tried Fleet" issue template when the release is made. It asks what worked, what stopped you and which system you use. Link it in the README and in each post. If macOS is the most common reason to leave, that is the argument for taking up [#40](https://github.com/glahoti/harness-fleet/issues/40) again.

## Risks

- **A vendor builds it in.** OpenAI already has the plugin for Claude Code. Being neutral between vendors is what they are least likely to copy.
- **Terms change.** Fleet depends on vendors allowing headless use on a subscription. [What they say today](faq.md#can-my-account-be-blocked-for-using-these-clis-this-way).
- **Comparisons go out of date.** Check [the comparison](alternatives.md) at each release.

## Decisions for the maintainer

1. **Launch on Ubuntu only, or wait for macOS?** Recommended: launch on Ubuntu, and let the answers decide about macOS.
2. **Start the Claude Code plugin now?** Recommended: yes, as our own marketplace, without holding up the announcement.
3. **GitHub Pages at `glahoti.github.io/harness-fleet`, or an own domain?** Recommended: GitHub Pages if the account name is final. If it may change again, use an own domain from the start, because the address contains the account name.
4. **Is a public plan fine?** Recommended: yes. Nothing here is secret, and the rest of the project is open too.
5. **Release without API key support and pinned smoke tests?** Recommended: yes, and say in the release notes which CLI versions were tried.

## Issues

| Work | Issue |
| --- | --- |
| Baseline, settings, monthly measuring, lists, announcement | Stay in [#70](https://github.com/glahoti/harness-fleet/issues/70), which stays open |
| Antigravity check | [#41](https://github.com/glahoti/harness-fleet/issues/41) |
| Site, results page, plugin, release with demo and "I tried Fleet" template | One new issue each, after approval |
