"""
The quality gate: `qa gate` fails the CI when quality regresses (website/docs/quality-gate.mdx, docs/rfcs/gate-*.md).

- `config`: the rules, from qaboard.yaml and the project's owners. `sentences` says them in plain words
- `checks`: checks them on the comparison the server makes. `accept`: regressions that people accept in a comment
- `command`: `qa gate` itself. `setup`: its options that help write rules: `init`, `explain`, `backtest`, on past `results`
- `report`: what people read. `forges` posts it on GitHub and GitLab, `junit` writes it for CIs
"""
