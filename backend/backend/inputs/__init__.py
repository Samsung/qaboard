"""
Inputs and their collections (docs/design/inputs-and-collections.md). The API: api/inputs.py, api/collections.py.

- `collections`: the rules. `catalog`: the SQL. `scopes`: which projects share inputs. `same_inputs`: batches that ran the same ones
- `files`: whether they're still there. `dates`: when they were recorded. `folders`: inputs that are folders. `previews`: sent by `qa`
- `metadata_store`, `metadata_sync`: the metadata filters of the Inputs page, counted fast
- `annotations`: the rules of annotations of inputs, in sets (annotations). `annotation_catalog`: their SQL. `lineage`: which runs and inputs an input was made from
"""
