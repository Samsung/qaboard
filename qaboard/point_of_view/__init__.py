"""
What to think of a commit's results, in a sentence or two, and which run to open first: the commit page's glance, by rules.
Design and evaluation: docs/design/point-of-view.md.

- `facts.py`: what the sentences are made from, computed from the evidence `qa mcp` answers with (qaboard/evidence/answers.py). It
  looks for what averages hide: runs that get worse together, a metric that pays for another, tests that are gone.
- `rules.py`: the sentences. They describe, they don't judge: whether a change is good enough is the gate's to say, and
  people's.

The commit page has its own version in JavaScript, webapp/src/pointOfView/, that must say the same.

Nothing here knows the server: backend/backend/api/point_of_view.py serves it to `qa gate`, tests/scripts/point_of_view/evaluate.py measures it
on recorded cases.
"""
