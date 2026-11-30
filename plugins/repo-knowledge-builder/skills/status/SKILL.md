---
name: status
description: Show whether the PR quiz gate is on in this repo and with what settings, or list every repo where it is on.
argument-hint: "[--all]"
---

Run `rkb status $ARGUMENTS` in the repo (or `rkb status -C <repo path>`; `rkb status --all` lists every repo the gate has seen) and show the output to the user. To turn the gate on in a repo, use the `repo-knowledge-builder:setup` skill.
