# Plan: Resolve Issue #13 — widen fine-grained PAT scopes (owner action, then verify)

**Issue:** https://github.com/NRC2021/pickle-negatives/issues/13
**Prepared by:** Boss Pickle, 2026-11-29 · **Scale:** small — one owner-gated
action, one verification lane

---

## Goal

Make the default `gh` token (fine-grained PAT stored in the keyring,
account NRC2021) fully capable of issue/PR management, then retire the
classic-PAT fallback embedded in the `origin` remote URL. After this
lands, agents operate with the default token alone and the plaintext PAT
leaves `.git/config`.

## Verified current state (2026-11-29, this session)

- Default token: fine-grained PAT in the keyring
  (`github_pat_11BCCIKNI0yXI2PDqWafSf_…` — the value `gh auth status`
  shows masked on this host), account NRC2021, git protocol https. No
  `GH_TOKEN`/`GITHUB_*` environment variables are set.
- `gh issue comment 13 …` with the default token **still fails**:
  `GraphQL: Resource not accessible by personal access token
  (addComment)` — re-verified minutes before this doc was written. The
  probe body was prepared so that a success would itself have been the
  evidence on the issue.
- All repo labels exist (`bug`, `priority-high`, `infrastructure`, …),
  so the empty assignees/labels on issue #11 were permission failures,
  not missing labels.
- **Trap for future agents:** `gh api repos/NRC2021/pickle-negatives
  --jq .permissions` returns
  `{"admin":true,"maintain":true,"pull":true,"push":true,"triage":true}`.
  That reflects the **account's ownership** of the repo, not the
  fine-grained token's granular scopes. It is not evidence that the
  token can comment, label, or push — do not use it to declare #13
  resolved. The only valid evidence is the operation succeeding.
- The classic PAT embedded in `git remote get-url origin` remains the
  only working path for comments, labels, assignees and PRs. It carried
  every issue closure today (#1–#14). The extraction pattern that
  avoids echoing it is documented in
  [`issue-11-right-click-launch-crash-fix.md`](issue-11-right-click-launch-crash-fix.md),
  "Constraints + conventions".

## Why no agent can finish this alone

Fine-grained PAT scopes are editable only by the signed-in account owner
in the GitHub web UI (Settings → Developer settings). There is no API or
CLI route by which a token can widen its own scopes — by design. The
account owner is River / Luz (human). This is the single roadblock;
everything after it is agent-executable.

## Block O — owner action (the gate)

Sign in to github.com as **NRC2021**, then:

1. Settings → Developer settings → Personal access tokens →
   **Fine-grained tokens**.
2. Select the token whose value starts
   `github_pat_11BCCIKNI0yXI2PDqWafSf_…` (the one `gh auth status`
   shows on this host).
3. Confirm *Repository access* includes `NRC2021/pickle-negatives`
   (or is set to "All repositories").
4. Under *Repository permissions*, set:
   - **Metadata:** Read-only (mandatory; almost certainly already set)
   - **Issues:** Read and write
   - **Pull requests:** Read and write
   - **Contents:** Read and write
5. Save. GitHub applies permission edits to a fine-grained token
   **without regenerating** its value — the keyring entry stays valid.
   **Only if you regenerate the token** (or prefer a fresh one): run
   `gh auth login` → GitHub.com → paste the new token, so the keyring
   replaces the old value; confirm with `gh auth status`.

Then tell any agent "the scopes are widened" — that unblocks Block V.

## Block V — verification (any agent, post-widening, default token only)

Run from the repo root. Every command must succeed with **no**
`GH_TOKEN`/classic-PAT fallback in play.

| # | Command | Expected |
|---|---------|----------|
| V1 | `gh issue comment 13 --repo NRC2021/pickle-negatives --body 'Verification: default token comment works (issue #13 criterion 1).'` | comment visible on #13 |
| V2 | `gh label create pn-verify-probe --repo NRC2021/pickle-negatives --color 0e8a16 --description 'temporary probe for issue #13 verification'` then `gh label delete pn-verify-probe --repo NRC2021/pickle-negatives --yes` | both succeed; no leftover label |
| V3 | `gh issue edit 13 --repo NRC2021/pickle-negatives --add-assignee @me` then `gh issue view 13 --repo NRC2021/pickle-negatives --json assignees --jq '.assignees[].login'` | `NRC2021` is retained |
| V4 | `gh issue create --repo NRC2021/pickle-negatives --title 'probe: assignee/label retention (issue #13)' --body 'Temporary verification issue for #13 — closed immediately after checking.' --assignee @me --label infrastructure` then `gh issue view <n> --repo NRC2021/pickle-negatives --json assignees,labels` | both retained — no silent drops; close the probe with `gh issue close <n> --repo NRC2021/pickle-negatives --comment 'probe closed: #13 criterion verified'` |
| V5 | on a trivial docs branch: `gh pr create --repo NRC2021/pickle-negatives --base main --head <branch> …` then `gh pr merge <branch> --repo NRC2021/pickle-negatives --merge` | both succeed with the default token |
| V6 | de-tokenized push: `gh auth setup-git` → `git remote set-url origin https://github.com/NRC2021/pickle-negatives.git` → `git switch -c probe/v6-push` → commit a one-line docs tweak → `git push -u origin probe/v6-push` → `git push origin --delete probe/v6-push` | push **and** branch-delete succeed via the gh credential helper, no PAT in `git remote -v` |

## Block H — hardening (after V1–V6 pass)

1. De-tokenize the remote (V6 does this); confirm `git remote -v` shows
   no embedded PAT.
2. Update agent-facing docs so nobody re-introduces the fallback or
   extracts the (now removed) PAT from the remote URL:
   - `AGENTS.md` — in Git conventions, replace the classic-PAT fallback
     note with "all issue/PR operations use the default `gh` token";
   - `docs/plans/issue-11-right-click-launch-crash-fix.md` — note at the
     top of "Constraints + conventions" that the GitHub auth fallback
     is retired since #13.
3. CHANGELOG entry under `## [Unreleased]` → **Fixed** (infrastructure):
   default token now covers issue/PR management; the remote URL no
   longer embeds a PAT.
4. Close #13 by attaching the V1–V6 transcript (project rule: no issue
   closes without a passing test).
5. TASK_BOARD: move BLK-005 (and the ISS-13 row) to Completed.

## Acceptance criteria

From issue #13, verbatim:

- [ ] `gh issue comment`, `gh label create`, `gh issue edit
      --add-assignee`, `gh pr create` and `gh pr merge` all succeed with
      the default token (no `GH_TOKEN` fallback)
- [ ] A fresh issue created with `--assignee` / `--label` retains them
      (no silent drops)
- [ ] If the remote is de-tokenized, `git push` still works via the
      credential helper

## Hard constraints

None of the project hard constraints are touched here (no sudo, pip,
VueScan or reverse engineering; originals never read or written). Do not
echo either token's value into any transcript; the fallback extraction
pattern already avoids printing it.
