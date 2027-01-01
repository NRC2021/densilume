---
name: todo
description: Show the co-owner who is asking what is waiting for them on GitHub, what they are waiting for from the other co-owner, and which unstarted work suits them. Use for /todo, or for questions like "what needs my input?", "what am I waiting on River for?" or "what should I pick up next?".
allowed-tools: Bash(gh api user --jq .login), Bash(git fetch -q origin), Bash(gh pr list:*), Bash(gh pr view:*), Bash(gh issue list:*), Bash(gh issue view:*), Bash(git merge-tree:*)
---

# /todo

Give River or Luz a short, current overview of what needs them. **Only read.** Don't approve,
merge, assign, comment, push or edit anything as part of this skill, and don't start on an item
until the user picks it.

## 1. Who is asking

`gh api user --jq .login` tells you. Everything below is from that person's side.

| Login | Co-owner | Work that suits them |
|---|---|---|
| `LRobles917` | Luz, CSE | Senior engineering: architecture other work builds on, anything that could lose or damage files, migrations, security, wide refactors |
| `NRC2021` | River, CEO and QA | Product decisions (`needs-decision`, open scope questions), checks in the running app, anything labelled `needs-scanner` |

Any other login: ask who they are. Call the user "you" and the other co-owner by name.

## 2. Collect the facts

Always fetch again, also when an earlier answer is in the conversation: both sides merge often.
Run each command on its own, so that no output is cut off. `gh` fills in `{owner}` and `{repo}`; you
fill in what is in `<angle brackets>`.

```bash
git fetch -q origin

# Open pull requests, with every review and the commit it was given on
gh pr list --state open --limit 100 --json number,title,url,author,assignees,reviewRequests,isDraft,mergeable,headRefName,headRefOid,additions,deletions,changedFiles,statusCheckRollup,reviews \
  --jq '.[] | {number, title, url, author: .author.login, assignees: [.assignees[].login], requested: [.reviewRequests[].login], isDraft, mergeable, branch: .headRefName, head: .headRefOid[:7], size: "\(.changedFiles) files, +\(.additions) -\(.deletions)", checks: ([.statusCheckRollup[] | .conclusion // .state] | unique), reviews: [.reviews[] | "\(.author.login) \(.state) on \(.commit.oid[:7])"]}'

# Open issues, with the blockers that are still open and the latest comment
gh api graphql --paginate -F owner='{owner}' -F name='{repo}' -f query='
  query($owner: String!, $name: String!, $endCursor: String) {
    repository(owner: $owner, name: $name) {
      issues(first: 100, states: OPEN, after: $endCursor) {
        pageInfo { hasNextPage endCursor }
        nodes { number title url
          labels(first: 20) { nodes { name } }
          assignees(first: 5) { nodes { login } }
          blockedBy(first: 50) { nodes { number state } }
          comments(last: 1) { nodes { author { login } createdAt bodyText } } } } } }' \
  --jq '.data.repository.issues.nodes[] | {number, title, url, labels: [.labels.nodes[].name], assignees: [.assignees.nodes[].login], openBlockers: [.blockedBy.nodes[] | select(.state == "OPEN") | .number], lastComment: (.comments.nodes[0] | if . then "\(.author.login) \(.createdAt[:10]): \(.bodyText[:200])" else null end)}'

# The other co-owner's comments of the last 14 days, also on merged pull requests and closed issues
gh api --paginate "repos/{owner}/{repo}/issues/comments?per_page=100&since=$(date -u -d '14 days ago' +%Y-%m-%dT%H:%M:%SZ)" \
  --jq '.[] | select(.user.login == "<other login>") | "#\(.issue_url | split("/")[-1]) \(.created_at[:10]): \(.body | gsub("\\s+"; " ") | .[:160])"'
```

Then read in full every open PR that isn't the user's own, and every thread where the other co-owner
spoke last. The excerpts above are cut short, and the actual question is often at the end. Keep the
`--json` form: without it, `gh` 2.46 on the project host can fail with the `Projects (classic)` error.

```bash
gh pr view <n> --json title,body,comments,reviews
gh issue view <n> --json title,body,comments
gh api "repos/{owner}/{repo}/pulls/<n>/comments" --jq '.[] | "\(.user.login) \(.path):\(.line): \(.body)"'   # comments on lines
```

For the open PRs, check which ones conflict with each other. It changes the order to take them in:

```bash
git merge-tree --write-tree --name-only origin/<branch A> origin/<branch B>   # exit 1 = conflict, files listed
```

`mergeable: UNKNOWN` means GitHub is still working it out. Check that branch against `origin/main`
with the same command.

## 3. Sort them

**Waiting for the user**
- PRs to review: not a draft, and the user is the assignee or requested reviewer. If the assignee and
  the "not the author" rule disagree, go by the assignee: a PR can be opened from one account and
  hold the other's work.
- Not when the user has already requested changes on the current `head`: the PR then waits for its
  author, even though it is still assigned to the user.
- An approval counts only for the commit it was given on. If `head` has moved since, the PR needs a
  new approval. An approval can also be a written comment that names the PR.
- PRs that are approved and only need the user's yes to merge.
- The user's own PRs with changes requested, failing checks or a conflict with `main`.
- Questions from the other co-owner that the user hasn't answered. Read to the end of the thread
  before calling one open.
- Things the user promised in a comment and hasn't done yet.

**Waiting for the other co-owner**
- The user's PRs that are ready and have no approval on the current commit, PRs on which the user
  requested changes, and the user's unanswered questions. Say what each one holds up.
- A PR of the user's that conflicts with `main` or fails its checks can be in both groups: say what
  the user has to do first.

**Not started, and suited to the user**
- Open issues that fit the user's row in the table, without a PR, a branch named after the issue or a
  comment that claims them. Leave out tracking issues and issues assigned to the other co-owner.
- Split them into "can start now" (no open blockers) and "blocked", and name the blockers. If nothing
  can start now, say so, and say which single step would unblock the most.
- At most seven, the soonest to open up first. For River, add the hands-on checks still listed under
  "Not verified" in recently merged PRs.
- In each group: bugs first, then small features, then larger features, then chores. A blocker takes
  the priority of what it blocks.

If the user has said that something is handled elsewhere, leave it out or mark it so. Don't offer to
do it.

## 4. Write the answer

- Start with one or two sentences: how many items need the user, how many wait for the other
  co-owner, and whether anything new can start.
- Then one table for each of the three groups, with a link on every number. Use the session's inline
  UI if it has one, otherwise Markdown tables. Leave out an empty group and say it is empty.
- Each row says what it is in plain words and the one thing to know: what it unblocks, a conflict, a
  risk, or what hasn't been checked by hand. Give PR sizes as files and lines.
- Put the PRs to review in the order you would take them, and say why if a conflict decides it.
- Mark your own judgement as such, for example which issues suit the user.
- Don't estimate how long anything takes.
