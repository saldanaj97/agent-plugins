# Filing quiz rounds in Notion

Follow this only when `rkb record` prints a Notion line. That happens when Notion filing is on: either the settings file `~/.config/repo-knowledge-builder/notion.json` is enabled (`rkb notion` shows it), or the user set the plugin's `notion_data_source` option. You need a connected Notion MCP server. The local record that `rkb` wrote is the fallback, so if Notion fails, tell the user and stop there.

## The project hub

`rkb record` prints the repo's project hub, or says that none is on file.

When none is on file and it names a Projects data source:
1. Query that data source for the row whose match property (usually `Repo`) equals the repo URL it printed.
2. If exactly one row matches, run `rkb notion set-project <that row's URL>`. It saves the hub in the settings file, so later rounds find it without a lookup.
3. If no row matches, or more than one does, leave **Project** empty and tell the user which repo has no hub. Don't create a project page.

You may also edit `notion.json` directly. Its `projects` map is keyed by the repo's `owner/name`.

Each PR gets exactly one row in the data source, however many rounds it takes.

## Find or create the row

1. Query the data source for a row whose `PR` property is this PR's URL. Before the PR exists, match on `Branch` instead, and fill in `PR` once it opens.
2. If a row exists, update it and append the new round to its body. Never create a second row for the same PR.
3. If no row exists, create one. Use the data source's `Quiz` template if it has one.

## Properties

Fill each of these that the data source has. Skip any it doesn't have, and never create properties.

- **Name:** `Quiz: <what the PR does>`.
- **Type:** `Quiz`.
- **Project:** the project hub `rkb record` printed, or the one you just looked up. Leave it empty if there is none.
- **Date:** the day of the latest round.
- **Branch:** the branch name.
- **Commit:** the full SHA of the latest round.
- **PR:** the PR's URL.
- **Rounds:** the number of rounds so far.
- **Asked** and **Correct:** totals over all quiz rounds. Count the questions actually asked.
- **Passed:** ticked once any round passes.
- **Topics:** every topic the questions covered. Reuse existing options, and add a new one only when none fits.

## Page body

Mirror the local Markdown record that `rkb record` printed:

1. A summary callout at the top: the rounds, each round's score, and whether the PR passed. Update it on every round.
2. One `## Round N (YYYY-MM-DD): correct/asked` section per round. A bypassed round is `## Round N (YYYY-MM-DD): bypassed`.
3. Inside each round, one `### QN` per question with: the question, the choices, the user's answer, the grade, the correct answer, why, and the proof.
4. The planned questions that weren't asked, with the reason.
5. A single `## Study next` list at the end, with one line per miss across all rounds. Merge new misses into it rather than starting a second list.

Bypassed rounds are filed the same way, and they leave **Passed** unticked.
