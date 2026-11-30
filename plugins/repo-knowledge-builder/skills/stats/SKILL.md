---
name: stats
description: Show PR quiz stats — pass rate, bypass rate, answer accuracy and the topics missed most — across repos or for one repo.
argument-hint: "[--repo NAME]"
---

Run `rkb stats $ARGUMENTS` and show the table to the user. Then name the one or two topics missed most and suggest the user review them. To study a specific miss, the per-PR records (path shown by `rkb status`) list each miss under "Study next".
