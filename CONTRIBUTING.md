# Contributing

Most help needed is about the data of one country. No code is needed for it.

- **A place is wrong** (in the wrong spot, not a place to visit, a bad name): add it to `fixes/<cc>.json` (`hide`, `rename`,
  `coordinates` as `[longitude, latitude]`), with a `note` saying why and where the right value comes from. Fix Wikipedia or Wikidata
  too when you can: that helps everyone. The open issue "Coordinates to check" (and the release's `coordinates-to-check.csv`) lists the
  places each month's build could not place for sure, the most popular first: a good place to start.
- **Places are missing**: often the country's Wikipedia names a category differently ("Shrines in Japan", not "Hindu temples in Japan").
  Add it to `countries/<cc>.json` under `extra_wikipedia`, with the depth to read it to under `depth`.
- **Something that is not a place gets in** (stadiums, offices): a word for it in `config/filters.json`, if it is true in every country.

Check a change with a quick build of that country before you open the pull request:

```
make setup                                   # once: the pre-commit hooks (ruff, tests)
WIKIPLACES_CONTACT=you@example.com python3 -I scripts/build_places.py np --expect "Pashupatinath Temple"
make check                                   # ruff, file checks and unit tests
```

Builds read Wikipedia slowly on purpose. Please do not run several at once from one machine.
