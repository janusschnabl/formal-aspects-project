"""Parser for the multi-agent net text format.

    index: K = 1..3, S = {north, south}      # named index sets

    agent: Customer                          # starts the agent net N_Customer
      places: home, waiting, served          # P_a
      transitions: arrive, leave, buy[k] for k in K    # T_a
      labels: buy[k]=serve[k] for k in K     # l_a; unlisted transitions are silent
      arcs: (home, arrive, *) (arrive, waiting, *)     # F_a with W_a:
            (waiting, buy[k]) (buy[k], served) for k in K  #   weight 1, k > 1, or *
      read: (served, leave)                  # C_a, read arcs (place, transition)

    initial: home=3                          # M0, unlisted places are 0
    final: home + served = 3, served >= 1    # one alternative of MF per 'final:'
    unrestricted final: served=3             # ignore all unlisted places
    ctl: can_finish = AG EF IsFinal          # one named formula per line

Rules:
  - '#' starts a comment. A line without a keyword continues the previous section.
  - `for v in SET, w in SET2` at the end of a line repeats everything on that line
    for each combination of values. SET is `a..b`, `{x, y, z}` or a name from `index:`.
    Inside brackets, `v`, `v+1` and `v-1` are replaced by the value.
    Multiple indices use repeated brackets, e.g. q[i][j], never q[i,j].
    Expanded names keep this syntax; checker keywords are allowed.
  - Arc weights and initial counts may be `|SET|` or `k*|SET|`, the size of an
    index set times k, e.g. (pool, start, 2*|T|) or pool=2*|T|.
  - `places`, `transitions`, `labels`, `arcs`, `read` belong to the most recent `agent:`.
"""

from __future__ import annotations

import itertools
import re

from ..names import validate_agent_name
from ..net import Place
from ..parser import FinalEntry, ParseError, _scan, build_final_clause, final_pattern, read_ctl, read_final_entries
from .model import VAR, AgentNet, MultiAgentNet, SourceFinal, Weight

IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
NAME = rf"{IDENT}(?:\[[^\]\[]*\])*"          # p, p[i], or p[i][j]
KEYWORDS = ("agent", "index", "places", "transitions", "labels", "arcs", "read", "initial", "final", "unrestricted final", "ctl")
AGENT_SECTIONS = ("places", "transitions", "labels", "arcs", "read")
SILENT = ("eps", "epsilon", "ε", "tau")

KEYWORD_RE = re.compile(rf"^({'|'.join(KEYWORDS)})\s*:(.*)$".replace("unrestricted final", r"unrestricted\s+final"))
FOR_RE = re.compile(r"\bfor\b(.*)$")
BINDING_RE = re.compile(rf"({IDENT})\s+in\s+(\{{[^}}]*\}}|-?\d+\s*\.\.\s*-?\d+|{IDENT})")
INDEX_DEF_RE = re.compile(rf"({IDENT})\s*=\s*(\{{[^}}]*\}}|-?\d+\s*\.\.\s*-?\d+)")
BRACKET_RE = re.compile(r"\[([^\]\[]*)\]")
COUNT = rf"(?:\d+\s*\*\s*)?\|\s*{IDENT}\s*\||\d+"   # 3, |T| or 2*|T|
ARC_RE = re.compile(rf"\(\s*({NAME})\s*,\s*({NAME})\s*(?:,\s*({COUNT}|\*)\s*)?\)")
READ_RE = re.compile(rf"\(\s*({NAME})\s*,\s*({NAME})\s*\)")
ASSIGN_RE = re.compile(rf"({NAME})\s*=\s*({COUNT})")
FINAL_RE = final_pattern(NAME)
LABEL_RE = re.compile(rf"({NAME})\s*=\s*({NAME}|ε)")
NAME_LIST_RE = re.compile(NAME)


# ---- index sets and `for` expansion ---------------------------------------

IndexValue = int | str


def _parse_set(text: str, indices: dict[str, list[IndexValue]], lineno: int) -> list[IndexValue]:
    text = text.strip()
    if m := re.fullmatch(r"(-?\d+)\s*\.\.\s*(-?\d+)", text):
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo > hi:
            raise ParseError(lineno, f"empty range {text}")
        return list(range(lo, hi + 1))
    if text.startswith("{"):
        items = [s.strip() for s in text[1:-1].split(",") if s.strip()]
        if not items:
            raise ParseError(lineno, "empty index set {}")
        out: list[IndexValue] = []
        for s in items:
            if re.fullmatch(r"-?\d+", s):
                out.append(int(s))
            elif re.fullmatch(IDENT, s):
                out.append(s)
            else:
                raise ParseError(lineno, f"bad index value {s!r}")
        return out
    if text in indices:
        return indices[text]
    raise ParseError(lineno, f"unknown index set {text!r} (define it with 'index: {text} = ...')")


def _substitute(body: str, env: dict[str, IndexValue], lineno: int) -> str:
    """Replace index expressions inside [...] using env, and normalise spacing."""

    def component(c: str) -> str:
        if "," in c:
            raise ParseError(lineno, "commas are not allowed inside names; use q[i][j] instead of q[i,j]")
        c = c.strip()
        m = re.fullmatch(rf"({IDENT})\s*(?:([+-])\s*(\d+))?", c)
        if m and m.group(1) in env:
            v = env[m.group(1)]
            if m.group(2):
                if not isinstance(v, int):
                    raise ParseError(lineno, f"cannot do arithmetic on non-numeric index {m.group(1)}={v!r}")
                v = v + int(m.group(3)) if m.group(2) == "+" else v - int(m.group(3))
            return str(v)
        if re.fullmatch(rf"-?\d+|{IDENT}", c):
            return c
        raise ParseError(lineno, f"bad index expression {c!r}")

    return BRACKET_RE.sub(lambda m: "[" + component(m.group(1)) + "]", body)


def _expand(body: str, indices: dict[str, list[IndexValue]], lineno: int) -> list[str]:
    """Split off a trailing `for ...` clause and return the body once per binding."""
    m = FOR_RE.search(body)
    if not m:
        return [_substitute(body, {}, lineno)]
    clause, body = m.group(1), body[: m.start()]
    bindings, pos = [], 0
    for b in BINDING_RE.finditer(clause):
        if clause[pos:b.start()].strip(" \t,"):
            break
        bindings.append((b.group(1), _parse_set(b.group(2), indices, lineno)))
        pos = b.end()
    if not bindings or clause[pos:].strip(" \t,"):
        raise ParseError(lineno, f"bad for-clause 'for{clause}' (expected 'for v in SET, ...')")
    names = [v for v, _ in bindings]
    if len(set(names)) != len(names):
        raise ParseError(lineno, "same variable bound twice in for-clause")
    return [
        _substitute(body, dict(zip(names, combo)), lineno)
        for combo in itertools.product(*(vals for _, vals in bindings))
    ]


def _count(text: str, indices: dict[str, list[IndexValue]], lineno: int) -> int:
    """Evaluate a COUNT: a number, |SET| (the size of an index set) or k*|SET|."""
    if "|" not in text:
        return int(text)
    factor, _, size = text.rpartition("*")
    name = size.strip().strip("|").strip()
    if name not in indices:
        raise ParseError(lineno, f"unknown index set {name!r} in {text.strip()!r} (define it with 'index: {name} = ...')")
    return (int(factor) if factor.strip() else 1) * len(indices[name])


def _unique(items: list, expanded: bool) -> list:
    """Drop repeats produced by expanding a for-clause over items that don't use the variable."""
    if not expanded:
        return items
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _hint(name: str) -> str:
    if any(re.fullmatch(IDENT, m.group(1)) for m in BRACKET_RE.finditer(name)):
        return " (missing a 'for ... in ...' clause on this line? it only applies to its own line)"
    return ""


def _check_name(name: str, lineno: int) -> None:
    try:
        validate_agent_name(name)
    except ValueError as e:
        raise ParseError(lineno, str(e)) from None


# ---- main parser ------------------------------------------------------------

def parse(text: str) -> MultiAgentNet:
    indices: dict[str, list[IndexValue]] = {}
    agents: dict[str, AgentNet] = {}
    kind: dict[str, tuple[str, str]] = {}          # name -> ("place"|"transition", agent)
    arc_lines: list[tuple[int, AgentNet, str, str, Weight]] = []
    read_lines: list[tuple[int, AgentNet, str, str]] = []
    label_lines: list[tuple[int, AgentNet, str, str | None]] = []
    initial_lines: list[tuple[int, str, int]] = []
    final_lines: list[list[FinalEntry]] = []
    unrestricted_final_lines: list[list[FinalEntry]] = []
    ctl_properties: dict[str, str] = {}

    agent: AgentNet | None = None
    section: str | None = None

    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = KEYWORD_RE.match(line)
        if m:
            section, body = " ".join(m.group(1).split()), m.group(2).strip()
            if section == "final":
                final_lines.append([])
            elif section == "unrestricted final":
                unrestricted_final_lines.append([])
        elif section is None:
            raise ParseError(lineno, f"expected a keyword ({', '.join(k + ':' for k in KEYWORDS)}), got {line!r}")
        else:
            if section == "ctl":
                raise ParseError(lineno, "each CTL property must be a single 'ctl: name = formula' line")
            body = line

        if section == "agent":
            if not re.fullmatch(IDENT, body):
                raise ParseError(lineno, f"bad agent name {body!r}")
            if body in agents:
                raise ParseError(lineno, f"agent {body!r} defined twice")
            agent = agents[body] = AgentNet(body)
            section = "agent-header"
            continue
        if section == "agent-header":
            raise ParseError(lineno, f"unexpected {line!r} after 'agent:' line")
        if section == "index":
            for mm in _scan(body, INDEX_DEF_RE, lineno, "index definition (expected NAME = a..b or NAME = {x, y})"):
                if mm.group(1) in indices:
                    raise ParseError(lineno, f"index set {mm.group(1)!r} defined twice")
                indices[mm.group(1)] = _parse_set(mm.group(2), indices, lineno)
            continue
        if section == "ctl":
            read_ctl(body, lineno, ctl_properties)
            continue
        if section in AGENT_SECTIONS and agent is None:
            raise ParseError(lineno, f"'{section}:' must come after an 'agent:' line")

        bodies = _expand(body, indices, lineno)

        if section in ("places", "transitions"):
            names = _unique([n.group(0) for b in bodies for n in _scan(b, NAME_LIST_RE, lineno, "name")], len(bodies) > 1)
            what = "place" if section == "places" else "transition"
            for n in names:
                _check_name(n, lineno)
                if n in kind:
                    k, a = kind[n]
                    raise ParseError(lineno, f"{n!r} already declared as a {k} of agent {a}")
                kind[n] = (what, agent.name)
                (agent.places if what == "place" else agent.transitions).append(n)

        elif section == "labels":
            for t, l in _unique([(m.group(1), m.group(2)) for b in bodies for m in _scan(b, LABEL_RE, lineno, "label (expected transition=label)")], len(bodies) > 1):
                if l not in SILENT:
                    _check_name(l, lineno)
                label_lines.append((lineno, agent, t, None if l in SILENT else l))

        elif section == "arcs":
            for src, dst, w in _unique([(m.group(1), m.group(2), m.group(3)) for b in bodies for m in _scan(b, ARC_RE, lineno, "arc (expected (x, y), (x, y, n) or (x, y, *))")], len(bodies) > 1):
                arc_lines.append((lineno, agent, src, dst, VAR if w == "*" else _count(w or "1", indices, lineno)))

        elif section == "read":
            for p, t in _unique([(m.group(1), m.group(2)) for b in bodies for m in _scan(b, READ_RE, lineno, "read arc (expected (place, transition))")], len(bodies) > 1):
                read_lines.append((lineno, agent, p, t))

        elif section == "initial":
            entries = [(lineno, m.group(1), _count(m.group(2), indices, lineno)) for b in bodies for m in _scan(b, ASSIGN_RE, lineno, "marking entry (expected place=N)")]
            initial_lines.extend(_unique(entries, len(bodies) > 1))
        elif section in ("final", "unrestricted final"):
            constraints = [entry for b in bodies for entry in read_final_entries(b, FINAL_RE, lineno)]
            target = final_lines if section == "final" else unrestricted_final_lines
            target[-1].extend(_unique(constraints, len(bodies) > 1))

    # ---- semantic checks --------------------------------------------------

    def must_be(lineno: int, name: str, what: str, a: AgentNet | None, ctx: str) -> None:
        if name not in kind:
            raise ParseError(lineno, f"{ctx}: {name!r} is not declared{_hint(name)}")
        k, owner = kind[name]
        if k != what:
            raise ParseError(lineno, f"{ctx}: {name!r} is a {k}, expected a {what}")
        if a is not None and owner != a.name:
            raise ParseError(lineno, f"{ctx}: {name!r} belongs to agent {owner}, not {a.name}")

    for lineno, a, t, l in label_lines:
        must_be(lineno, t, "transition", a, "label")
        if t in a.labels:
            raise ParseError(lineno, f"transition {t!r} labelled twice")
        if l is not None and l in a.labels.values():
            other = next(x for x, y in a.labels.items() if y == l)
            raise ParseError(lineno, f"label {l!r} used twice in agent {a.name} ({other} and {t})")
        a.labels[t] = l
    for a in agents.values():
        for t in a.transitions:
            a.labels.setdefault(t, None)

    for lineno, a, src, dst, w in arc_lines:
        ctx = f"arc ({src}, {dst})"
        for n in (src, dst):
            if n not in kind:
                raise ParseError(lineno, f"{ctx}: {n!r} is not declared{_hint(n)}")
            must_be(lineno, n, kind[n][0], a, ctx)
        if kind[src][0] == kind[dst][0]:
            raise ParseError(lineno, f"{ctx} connects two {kind[src][0]}s")
        if (src, dst) in a.arcs:
            raise ParseError(lineno, f"{ctx} given twice")
        if w != VAR and w < 1:
            raise ParseError(lineno, f"{ctx}: weight must be a positive integer")
        a.arcs[(src, dst)] = w

    for lineno, a, p, t in read_lines:
        ctx = f"read arc ({p}, {t})"
        must_be(lineno, p, "place", a, ctx)
        must_be(lineno, t, "transition", a, ctx)
        if (p, t) in a.read_arcs:
            raise ParseError(lineno, f"{ctx} given twice")
        if (p, t) in a.arcs:
            raise ParseError(lineno, f"{ctx} is also an ordinary arc (read arcs and arcs must be disjoint)")
        a.read_arcs.append((p, t))

    initial = {}
    for lineno, p, n in initial_lines:
        must_be(lineno, p, "place", None, "initial marking")
        if p in initial:
            raise ParseError(lineno, f"initial marking: {p!r} given twice")
        initial[p] = n

    places = {Place(p) for a in agents.values() for p in a.places}

    def source_final(entries: list[FinalEntry], unrestricted: bool) -> SourceFinal:
        clause = build_final_clause(entries, places, unrestricted)
        counts = clause.fixed_counts()
        return clause.constraints if counts is None else {p.name: n for p, n in counts.items()}

    return MultiAgentNet(
        agents=agents,
        initial={p: n for p, n in initial.items() if n},
        finals=[source_final(f, False) for f in final_lines],
        unrestricted_finals=[source_final(f, True) for f in unrestricted_final_lines],
        ctl_properties=ctl_properties,
    )


def load(path: str) -> MultiAgentNet:
    with open(path, encoding="utf-8") as f:
        return parse(f.read())
