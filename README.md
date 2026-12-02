# ChrisTina

ChrisTina converts a multi-agent process model to a standard Petri net and checks which transitions can fire, whether the process can get stuck, and whether it can finish. The project includes airport boarding and swimming club models, plus a faulty version of each.

ChrisTina is named after a local diamond maker and Tina, the underlying tool it uses for verification.

## Run a model

Run the commands from the repository root with Python 3.10 or later. No third-party Python packages are required. **Generating SVG diagrams requires Graphviz** with its `dot` executable on your PATH. Tina and its verification tools are bundled for Windows x86-64 and Linux x86-64 (glibc 2.27+). For other platforms or a custom installation, see the [Tina setup notes](tools/tina/README.md).

Start by checking the included standard net for dead transitions.

```sh
python -m petrinet examples/two_dead.txt
```

The checker lists `t3` and `t4`. No token can reach the input place for `t3`, and `t4` needs two tokens where only one can ever arrive.

Run the full verification on the airport model with this command.

```sh
python -m petrinet examples/agents/airport.txt --agentnet --pipeline out/airport --no-graphviz
```

The airport model reports `Soundness: yes`. Every reachable marking still has a path to a final marking, even though a crew can keep retrying an inspection forever. The pipeline writes three files under `out/`.

| File | Contents |
| --- | --- |
| `airport.net` | The converted Petri net in Tina format |
| `airport-pruned.net` | A copy with transitions that can never fire removed |
| `airport-results.json` | Verification results, removed transitions, and counterexample traces |

To generate diagrams, omit `--no-graphviz`. The pipeline then also writes DOT and SVG files for the agent model, the converted net, and the pruned net. Add `--verbose` to print counterexample runs in the terminal. See [EXAMPLES.md](EXAMPLES.md) for all four case-study commands.

## Read the results

- **Deadlocks.** A deadlock is a reachable marking (distribution of tokens) where no transition can fire. The report checks separately whether any deadlock is outside the declared finals.
- **Completion.** “A global final is reachable from every reachable marking” means finishing always remains possible. “Every run visits a global final” asks whether finishing is inevitable. This can fail when a loop lets a run postpone finishing forever. A visit at the start counts, and transitions can still fire after a visit.
- **Agent soundness.** A model is sound when a global final always remains reachable, no unfinished agent type can become permanently unable to act, and every source activity can fire. An activity with several weight choices meets the source-activity requirement if at least one choice can fire. The report also checks completion for each agent type.
- **Custom properties.** The pipeline reports a yes/no result for each named CTL formula. A false property or an unsound model still counts as a completed check (exit code 0). Verification requires a bounded net. Input errors, timeouts, and checker errors return exit code 2.

## Write an input file

A standard net lists places, transitions, arcs, and initial token counts. Here `finish` moves the token from `ready` to `done`.

```text
places: ready done
transitions: finish
arcs: (ready, finish) (finish, done)
initial: ready=1
final: done=1
ctl: always_can_finish = AG (EF IsFinal)
```

Arc weights default to one. Use a third value such as `(ready, finish, 2)` for a weighted arc. Unlisted places start empty. A `final:` declaration requires all unlisted places to be empty too. Use `unrestricted final:` to let them vary. Multiple final declarations are alternatives. Without a final declaration, the pipeline skips global completion and agent soundness.

For multi-agent input, use one `agent:` block per type and pass `--agentnet`. Matching non-silent labels synchronize activities across types. Each local transition must have equal total fixed input and output weights. It can also have one pair of `*` arcs that move the same variable number of tokens, and `read:` arcs test for tokens without consuming them. The [airport input](examples/agents/airport.txt) shows all three with aircraft, crew, and passengers.

Run `python -m petrinet --help` for export, rendering, and timeout options. Run the tests with `python -m unittest discover -s tests -t .`.
