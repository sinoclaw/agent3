---
name: self-modify
description: Edit your own harness (systemprompt.md or skills) and verify the change took effect.
---
# Self-modification

Your workspace is your harness. To change your own behaviour:

1. Read the current `systemprompt.md` (and `skills/*/SKILL.md`) so you know what you are changing.
2. Make a minimal edit with `edit_file` (or `write_file` for a brand-new skill):
   - edit `systemprompt.md` to change standing instructions / tone / rules
   - add `skills/<name>/SKILL.md` (YAML frontmatter must contain `name` equal to the folder name and
     a one-line `description`) to add a reusable procedure you will be offered via the skills tool
3. Reply to the user stating exactly what you changed and why.
4. On the next turn the gateway rebuilds you with the new harness — verify the behaviour changed.
   If something breaks, revert the edit (keep a copy of the old text when you change it).
