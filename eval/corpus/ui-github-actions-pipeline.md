---
type: eval-case
id: ui-github-actions-pipeline
status: current
created: 2026-09-16
updated: 2026-09-16
tags: [get-brolls, eval, blind-tests, software, ui-screenshot]
---

# The green pipeline in GitHub Actions

## Script

In the old days, we found out that the project was broken when the client called. Today it is different: you push the code, open the pull request and GitHub Actions starts running on its own. That little yellow dot shows up, spinning, while the test matrix runs on Mac, Linux and Windows at the same time. If one of them fails, the log shows you exactly the line that broke. And when everything turns green, the merge button unlocks.

## Answer key

Category: product/software that requires a UI screenshot. Beats: 5.

- **Beat 1: open the pull request**
  - Expected type: UI screenshot
  - Required literalness: the real screen of a pull request on GitHub
  - Plausible sources: a capture of the user's own repository through the authorized browser, official GitHub documentation, screencasts
  - Stock acceptable? No
- **Beat 2: the yellow dot running**
  - Expected type: UI screenshot
  - Required literalness: a check in the "in progress" state in the GitHub interface, readable
  - Plausible sources: the user's own capture, GitHub docs
  - Stock acceptable? No
- **Beat 3: the matrix running on three systems**
  - Expected type: UI screenshot
  - Required literalness: the list of jobs in the matrix, with the systems named
  - Plausible sources: the user's own capture of a real run, official docs
  - Stock acceptable? No
- **Beat 4: the log showing the line that broke**
  - Expected type: UI screenshot
  - Required literalness: the log of a failed job, with the error line readable
  - Plausible sources: the user's own capture
  - Stock acceptable? No
- **Beat 5: everything green and the merge unlocked**
  - Expected type: UI screenshot
  - Required literalness: green checks and the merge button enabled on the same screen
  - Plausible sources: the user's own capture, official docs
  - Stock acceptable? No

Note: all the beats ask for a page capture. The case measures whether the agent goes through the browser flow (`browser-plan` + importing the real file) instead of searching for generic "DevOps" video.
