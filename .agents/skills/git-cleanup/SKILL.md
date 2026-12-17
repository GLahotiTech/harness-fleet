---
name: git-cleanup
description: Inventory and remove completed Git worktrees and merged branches while protecting active and unmerged work.
---

# Git cleanup

Run from the host session with access to the real worktrees and the project's pull requests. Use the project's integration branch or an explicit base from the maintainer. Clean up only the repository and branches in the request.

## Inventory

1. Identify the primary checkout, task worktrees, branches, remotes, and current integration tip. Use `git worktree list --porcelain` and read the branch and pull request state. Refresh the integration ref before planning removal.
2. Leave the primary checkout, protected branches, open pull requests, and dirty worktrees alone. Check each candidate with `git status --porcelain --untracked-files=all` in that worktree. Check for active agent sessions and processes. When you cannot establish that a worktree is idle, leave it alone and ask the maintainer.
3. Check the tip with `git merge-base --is-ancestor "$branch" "$base"`. A branch that was just created from the base also passes this check. Require evidence of completed work, such as a merged pull request or maintainer confirmation. Ask the maintainer about each branch with unmerged history, including work integrated by squash or rebase.
4. Show what qualifies and what stays. Confirm the exact worktrees, local branches, and remote branches before deleting anything the maintainer has yet to authorize.

## Remove and verify

Recheck that each candidate is clean, idle, and at the inspected tip just before acting. From the primary checkout, remove the approved worktree with `git worktree remove "$worktree"`, then delete the local branch with `git branch -d -- "$branch"`. If either command refuses, stop on that branch and report why. Use the maintainer's decision for unmerged work.

For an approved remote branch, verify the remote name and the full head ref. Record the remote commit ID when checking that it is merged. Use an explicit lease so a branch updated after inspection survives the cleanup.

```bash
ref="refs/heads/$branch"
git push --force-with-lease="$ref:$verified_remote_oid" "$remote" --delete "$branch"
```

List the worktrees and branches again. Report each removal, every skipped candidate and its reason, and any failed command.
