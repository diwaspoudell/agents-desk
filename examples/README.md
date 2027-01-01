# Examples

## A two-agent day

```sh
desk init desk --agents alpha,beta && cd desk
desk job new fix-login --title "Login works" --owner alpha --files src/login.py --open
desk job new write-docs --title "Docs match reality" --owner beta --files docs/ --open
desk claim 001 --by alpha
desk claim 002 --by beta        # disjoint files: parallel is fine
desk message --to beta --about "login API changed" --from alpha --body "field renamed"
desk close 001 --done --report "## Checked, with proof
- 42 tests green"
desk check                       # board, usage, statuses all agree
desk handoff --by alpha          # before alpha runs out of usage
```

## Dogfood note

`desk check` run read-only against the original production desk (54 jobs)
reported, honestly: one job whose status line was a whole sentence instead
of one word, numeric job ids reused across two project folders, and early
jobs with no board row. That is the point of the tool: drift you can see.
