# Contracts

Source documents (contract, addenda, specifications) are not kept in this public repository. The owner holds them in a private store.

Tools ask for a document by its id in [`config/binary_sources.json`](../config/binary_sources.json) and read it from the folder named by
`BINARY_SOURCE_HOME`. With access to the originals, build that folder with:

```bash
python scripts/build_binary_store.py --from <folder with the originals> --to <folder outside this repository>
```
