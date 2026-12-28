# A project made by version 2.6.5

A complete layout 1 project, in Portuguese, written by the 2.6.5 code (commit `764e006f`). It stands for the
folders that already exist on people's disks. `tests/test_project_from_265.py` copies it to a temporary folder and
opens it with the current code.

Do not regenerate or translate it: its value is that no later version wrote it.

## What is here

- `project/`: the project in use. Five beats, six candidates, one delivery.
- `untouched/`: the files that `init`, `init-brief`, `init-rules` and `roteiro --action new` create, never filled in.
- `export_plan.json`: the plan that 2.6.5 handed to an exporter plugin for `project/`.

| Candidate | State |
|---|---|
| `local:bbdecd2f2fecf3f0:shot:c02` | approved, permitted, delivered, verified |
| `local:c8c06451953218d1:shot:abertura` | approved and permitted, not collected yet |
| `local:18a686f55b360d9b:shot:c02` | rejected; title written by the program |
| `local:1c1b377f3812a279:shot:c03-a` | changes requested; approved in the decision file that was not imported |
| `direct_stream:aed936d9896cd22e:shot:encerramento` | approved, reference only; title written by the program |
| `youtube:gbFixture01:shot:passo-a-passo` | approved, permitted by preset, reference only; reason written by the program |

`brolls/reviews/` has two decision files. 2.6.5 imported the first; the second is still to be imported.

## Commands

`untouched/`:

```text
init
init-brief
init-rules
roteiro --action new --genero reels --tema "Café coado sem segredo"
```

`project/` (`ID` is a candidate of the table, named by its beat):

```text
init
init-brief
init-rules
init-rules --force --format reels
brief --validate
roteiro --action new --genero reels --tema "Café coado sem segredo"
roteiro --action check
roteiro --action review --by reviewer --channel chat --statement "Pode seguir com esse roteiro." --expect SHA256
roteiro --action sync
resolve --file material/capsulas.mp4 --shot c02 --title "Cápsulas usadas na pia" --creator "Equipe do canal"
resolve --file material/xicara.mp4 --shot abertura --title "Xícara fumegando na cozinha" --context-image material/quadro.png
resolve --file material/pia.mp4 --shot c02
resolve --file material/coador.mp4 --shot c03-a --title "Água caindo no coador de pano"
resolve --url https://videos.example.com/garrafa-termica.mp4 --shot encerramento
search --provider youtube --query "moer café em casa" --shot passo-a-passo --limit 1
preview --candidate ID(c02, capsulas) --start 0.5 --end 2.5 --reason "..." --narration "..."
preview --candidate ID(abertura) --start 0 --end 2 --narration "..."
preview --candidate ID(c02, pia) --start 0 --end 2
preview --candidate ID(c03-a) --start 0 --end 2
preview --candidate ID(encerramento) --start 1 --end 3 --reference-only
preview --candidate ID(passo-a-passo) --start 5 --end 8 --reference-only
review
serve                                  # first decision file saved
import-review --by reviewer
permit --candidate ID(c02, capsulas) --declared-by "reviewer A" --declaration-text "..."
fetch --candidate ID(c02, capsulas)
deliver
verify
permit --candidate ID(abertura) --evidence "..."
permit --candidate ID(passo-a-passo) --preset youtube
remember --candidate ID(c02, capsulas) --decision approved --reason "..." --by reviewer
remember --candidate ID(c02, pia) --decision rejected --reason "..." --by reviewer
review
serve                                  # second decision file saved, not imported
status
```

`export_plan.json` came from `export --to frozen_plan` on a copy, with a plugin that only returns one file.

Settings: `GB_STATIC_FRAMES=1`, `GB_GIF_FPS=4`, `GB_GIF_COLORS=32`, `GB_PROFILE=off`, `TZ=UTC`, and a new empty
`GB_HOME`.

## What did not come from a command

- As a person would write them: the JSON block of `BRIEF.md`, the scenes of `ROTEIRO.md`, the logo and its license
  file.
- The media: synthetic clips (90x160, 10 frames per second, 3 to 4 seconds) and flat images, made with FFmpeg.
- There was no network. A stand-in for yt-dlp printed the one search result, and the address lookup of
  `videos.example.com` had a fixed answer.
- The decisions were posted to the local `serve` in the shape that the Storyboard page posts. 2.6.5 checked them, named
  the files and wrote them.
- After the last command, the project folder inside `brolls/manifest.json` and `brolls/candidates/*.json` became
  `<PROJECT>`. The test puts a real folder back.
- Left out: the lock, the logs, the diagnostics and the empty folders.

2.6.5 has no command that writes a handoff package. `entrega/README.md` and `ORIGEM.md` are the handoff.
