# Generic twins

Synthetic documents for testing, demos and training. Each has the shape of one controlled document and none of its content.

| Same as the source | Replaced or left out |
|---|---|
| Paragraphs, headings and levels, tables, empty rows | All wording, from a fixed word list, chosen by position |
| Trigger words the engines look for (`shall`, `FAT`, `drawing`) | Values and units: `XX` |
| Numbering depth and hierarchy, identifier types | The numbers: renumbered in order of appearance, so some coincide |
| Which paragraphs repeat, also between revisions | Pictures (one placeholder), comments, tracked changes, embedded drawings, formulas, metadata |

A result on a twin shows that an engine works. It says nothing about the source document.

To rebuild after a source or extractor change, with the private store in `BINARY_SOURCE_HOME`:

```bash
python scripts/build_generic_twins.py --write --key <file outside this repository>
```

The key links twin numbers to real ones. It belongs in the private repository only.
