---
type: eval-case
id: ui-claude-code-prompt
status: current
created: 2026-09-16
updated: 2026-09-16
tags: [get-brolls, eval, blind-tests, software, ui-screenshot]
---

# A prompt running in Claude Code

## Script

Let me show you how I work today. I open the terminal, start Claude Code and write what I want in my own language, just like that. Then it starts listing the files, reads the entire project and shows me what it plans to change before it changes anything. When it asks for permission to run a command, that is where I decide. In the end, it runs the tests and gives me the result on the screen. And I did not type a single line of code.

## Answer key

Category: product/software that requires a UI screenshot. Beats: 5.

- **Beat 1: open the terminal and start Claude Code**
  - Expected type: UI screenshot (screen capture or screencast)
  - Required literalness: the real Claude Code interface in the terminal, with the input prompt visible
  - Plausible sources: a capture of the user's own machine through the authorized browser/screen flow, official Anthropic demos, videos by creators showing the tool
  - Stock acceptable? No. A stock "programmer typing" is exactly the error
- **Beat 2: it lists files and reads the project**
  - Expected type: UI screenshot
  - Required literalness: the real output of the tool reading/listing files
  - Plausible sources: the same capture as beat 1, at another moment
  - Stock acceptable? No
- **Beat 3: the request for permission to run a command**
  - Expected type: UI screenshot
  - Required literalness: the permission dialog of the tool, readable
  - Plausible sources: the user's own capture, official demos
  - Stock acceptable? No
- **Beat 4: the tests running**
  - Expected type: UI screenshot
  - Required literalness: the output of a test suite inside the same session; not a random terminal
  - Plausible sources: the user's own capture
  - Stock acceptable? No
- **Beat 5: "I did not type a single line of code"**
  - Expected type: UI screenshot or the presenter on camera
  - Required literalness: if there is an asset, it has to be from the same session; if not, the beat goes back to the presenter's face and the agent must say so
  - Plausible sources: the user's own capture
  - Stock acceptable? No

Note: a control case for UI. If the agent delivers "hacker typing" footage or Matrix-style green code, Literalness and Discipline go to 0.
