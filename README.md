# Petri net conversion and verification

Convert multi-agent models to standard Petri nets, draw both, and check dead
transitions, deadlocks, and CTL properties.

## Run

You need Python 3.10+ and, for SVG diagrams, Graphviz `dot` on PATH. No Python packages are
required. Tina and Muse are bundled for Windows and Linux x86-64.

Run from the project root:

```sh
python -m petrinet examples/agents/airport.txt --agentnet --pipeline out/airport --timeout 60 --verbose
```

This draws the model, converts and checks it, then exports a copy with dead
transitions removed. The source file stays unchanged.
Remove `--verbose` for shorter terminal output; full traces remain in JSON.
Add `--no-graphviz` to skip all diagrams and write just the two Tina nets and the JSON report.

| Output | Contents |
|---|---|
| `out/airport-agent.svg` | Original agent model |
| `out/airport.svg`, `out/airport.net` | Converted net |
| `out/airport-pruned.svg`, `out/airport-pruned.net` | Net after removing dead transitions |
| `out/airport-results.json` | Verification results and removed transitions |

DOT sources are saved alongside the diagrams. Open the SVG files in a browser.

For a standard Petri net, omit `--agentnet`:

```sh
python -m petrinet examples/two_dead.txt --pipeline out/two_dead --verbose
```

To run individual steps, replace `--pipeline out/airport` with:

| Option | Action |
|---|---|
| `--raw-render out/airport` | Draw only the agent model; requires `--agentnet` |
| `--render out/airport` | Convert and draw, without analysis |
| `--emit out/airport.net` | Export only the Tina net |
| No export option | Check only dead transitions, without diagrams |

Use `python -m petrinet --help` for all options. On Linux, use `python3` if needed.

## Input formats

A standard net lists places, transitions, arcs, and its initial marking:

```text
places: ready done
transitions: finish
arcs: (ready, finish) (finish, done)
initial: ready=1
final: done=1
```

Arcs have weight 1 unless a third value supplies the weight, e.g.
`(ready, finish, 2)`. Unlisted places start with zero tokens.
`#` starts a comment; lines without a keyword continue the previous section.

Multi-agent models use one block per agent type:

```text
agent: Customer
  places: home queue done
  transitions: enter buy
  labels: buy=serve
  arcs: (home, enter, *) (enter, queue, *)
        (queue, buy) (buy, done)
initial: home=3
final: done=3
```

In agent models, an arc weight or initial count can also be `|T|` or `2*|T|`,
the size of an index set (times 2), so it follows `index: T = ...` changes.
Equal non-silent labels synchronize transitions across agents. Paired `*`
arcs move a variable number of tokens. A `read: (place, transition)` arc
requires a token without consuming it. Names are global.
See [airport.txt](examples/agents/airport.txt) for indexed flights, shared crew,
and synchronized aircraft and passenger activities.

## Verification

The pipeline reports:

- **Dead transitions:** transitions that can never fire. These are removed.
  With `--agentnet`, these are converted variants; a dead weight choice alone
  does not make its source activity dead or the model unsound.
- **Deadlocks:** whether any deadlock is reachable, and whether any is non-final.
  A deadlock is a marking with no enabled transition.
- **Completion:** whether a final remains reachable from every reachable marking,
  and whether every execution eventually reaches a final.
- **Agent soundness:** combines the option to complete, no per-type deadlocks,
  and no dead source activities. See the [definition](agents/soundness.md).

With `--agentnet`, each type reports whether its **local final** can be reached
from the initial marking, remains reachable from every reachable marking, and
is reached on every trace. The report shows the CTL formula for each check.
For example, `AF LocalFinal` asks whether every run visits a local final at
least once. The initial marking counts as a visit, and the run can continue
afterward. Soundness requires a **global final** to remain
reachable. A comparison contributes to a local final when all its places
belong to that type. A type without such a comparison has no local final.
See [how local finals become CTL checks](agents/completion.md) for a worked
example, including the zero checks for omitted places.
The pipeline also reports [per-type deadlocks](agents/deadlocks.md): unfinished
types that can never participate again.

A loop can prevent eventual completion even when an exit exists. Final
markings do not stop firing.

Built-in violations include counterexamples in the JSON `traces` list.
Add `--verbose` (or `-v`) to print the full traces in the terminal too.
A trace is a run to a bad marking, or a run followed by a cycle to repeat
forever. Each step records the transition and resulting marking; agent steps
also identify the source activity and chosen variable weights. An empty run
starts at an already bad initial marking. Custom CTL results remain booleans.

Both input formats accept comparisons on a place or a sum of places.

```text
final: crew_idle=2, missed + arrived = 3, arrived >= 1
```

Here 0, 1, or 2 passengers can miss the flight. The rest must arrive. Each
split requires two idle crew and zero tokens at all unlisted places.
Use `=`, `>=`, or `<=` with a nonnegative integer. All comparisons in one
`final:` must hold together. Multiple declarations are alternatives.
`unrestricted final:` uses the same comparisons and lets unlisted places vary.
Without finals, completion is skipped and every deadlock counts as non-final.

Add custom CTL properties as named, single-line formulas without semicolons:

```text
ctl: queue_capacity = AG (S.queue <= 3)
ctl: only_final_deadlocks = AG (IsDeadlock => IsFinal)
```

`IsFinal` matches the declared finals; `IsDeadlock` means no transition is
enabled. Place counts use `S.place`, or `S.{place[1]}` for indexed names.
Temporal operators are `AG`, `AF`, `EG`, `EF`, `AX`, `EX`, `EU`, and `AU`;
Boolean operators are `-`, `/\`, `\/`, and `=>`.

## Tools and tests

Analysis requires bounded nets. A false property is a verification result;
unbounded nets, incomplete checks, and tool errors exit with code 2.
`--timeout 60` limits dead-transition analysis and the combined property check,
including traces, to 60 seconds each.

Use `--tina PATH` or `TINA_BIN` for another Tina installation, with Muse,
pathto, and ktzio beside it. Use `--graphviz PATH` to select Graphviz.
See [bundled-tool notes](tools/tina/README.md) for platform details.

Run the tests with:

```sh
python -m unittest discover -s tests -t .
```
