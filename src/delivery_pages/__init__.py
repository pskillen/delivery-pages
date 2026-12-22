"""Track a delivery in one YAML file that can't contradict itself.

Reading: `store.read(path)` gives a `model.Delivery`. Changing: `store.update(path, change)` with a function from
`changes`. `rules.problems(data)` is the only judge of whether a record is valid.
"""
