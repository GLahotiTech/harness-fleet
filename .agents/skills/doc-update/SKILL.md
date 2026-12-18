---
name: doc-update
description: Keep documentation and documenting comments concise and accurate when behavior, commands, configuration, or project workflow changes.
---

# Doc update

Use this skill after changing documentation or user-visible behavior and before opening or updating a pull request. Work in the project's task worktree. Read its documentation rules and scope the pass to the assigned change.

## Update the source of truth

- Describe the current behavior. Keep the reason for a local rule or invariant in the code or docstring closest to it. Keep user-facing instructions, project-wide decisions, and cross-module workflows in the relevant docs.
- Put command syntax in help and keep only the usage examples and context readers need. Verify examples against current help, configuration schemas, and safe test runs.
- Give each workflow one canonical description. Update its diagram first if it has one, then adjust examples and prose that explain decisions or prerequisites.
- Search for the old terms and paths across docs, examples, configuration, and comments. Replace duplicate facts with links to the source of truth. Update the documentation index when adding, moving, or deleting pages.
- Check related open work against the implementation. Keep unfinished work in the project's issue tracker or task index. Update issue state when the task authorizes it.

## Verify

Run the bundled checker against the target project after staging newly added docs. The checker needs Bash, Git and jq. Pass an absolute path to the skill's checker when running from another project. For a Harness Fleet checkout, run from its root.

```bash
bash .agents/skills/doc-update/check_refs.sh .
```

Fix broken local links and anchors. Review dates, counts, and time-sensitive wording in the advisory output. Verify facts that affect the change, give them a clear as-of date when appropriate, and remove stale claims. Check path references in code spans and examples against the target project. Follow redirects and verify external references where the change depends on them.

Report the changed docs, word counts before and after, checks performed, and any claims or examples you could not verify.
