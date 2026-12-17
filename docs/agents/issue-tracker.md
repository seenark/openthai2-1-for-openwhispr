# Issue tracker: Beads

Issues and specs for this repo live in **beads** (`bd`), a Dolt-backed issue tracker stored in `.beads/`. Run `bd prime` for the full command reference.

## Conventions

- Create an issue: `bd create "<title>" -d "<description>"` (add `-p <0-4>`, `-t <bug|feature|task|epic|chore>`; use `bd q` for quick capture that prints only the ID)
- Read an issue: `bd show <id>`
- List issues: `bd list --status=open`, `bd ready` for unblocked work
- Comment: `bd comment <id> "<text>"`
- Apply / remove a label: `bd label add <id> <label>` / `bd label remove <id> <label>`
- Dependencies: `bd link <id> <blocker-id>` (blocker-id blocks id); an issue is ready when all its blockers are closed
- Claim: `bd update <id> --claim`
- Close: `bd close <id>`
- Labels are free-form strings; no need to pre-create them.

## When a skill says "publish to the issue tracker"

Create a bead with `bd create`. A spec is an epic (`-t epic`) whose description holds the spec; tickets are child beads linked to it.

## When a skill says "fetch the relevant ticket"

Run `bd show <id>`.

## Wayfinding operations

Used by `/wayfinder`.

- **Map**: an epic bead labelled `map`; its description is the Notes / Decisions-so-far / Fog body.
- **Child ticket**: a bead linked to the map, question in the description, labelled with its type (`research`/`prototype`/`grilling`/`task`).
- **Blocking**: `bd link` dependencies. A ticket is unblocked when every blocker is closed.
- **Frontier**: `bd ready`, filtered to children of the map; first by ID wins.
- **Claim**: `bd update <id> --claim` before any work.
- **Resolve**: comment the answer, `bd close <id>`, then append a context pointer (gist + bead ID) to the map's Decisions-so-far.
