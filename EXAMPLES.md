# Reproduce the airport and swimming club results

Run any command from the project root with Graphviz `dot` on your PATH. Each run saves SVG diagrams and a JSON report in `out/`. Add `--verbose` to print full verification traces in the terminal.

## Airport

```sh
python -m petrinet examples/agents/airport.txt --agentnet --pipeline out/airport
```

## Faulty airport

```sh
python -m petrinet examples/agents/airport_faulty.txt --agentnet --pipeline out/airport_faulty
```

## Swimming club

```sh
python -m petrinet examples/agents/swimming_club.txt --agentnet --pipeline out/swimming_club
```

## Faulty swimming club

```sh
python -m petrinet examples/agents/swimming_club_faulty.txt --agentnet --pipeline out/swimming_club_faulty
```
