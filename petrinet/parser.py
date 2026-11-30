"""Read a Petri net from the plain-text format.

The format mirrors N = ((P, T, F), m_0):

    places: p1 p2 p3                  # P
    transitions: t1 t2                # T
    initial: p1=1 p3=2                # m_0 (places not listed get 0)
    final: p2 + p3 = 3, p2 >= 1      # final condition; unlisted places get 0
    unrestricted final: p2=3         # final clause; unlisted places may vary
    ctl: can_finish = AG EF IsFinal  # one named formula per line
    arcs: (p1, t1) (t1, p2)           # F, each arc is (place, transition)
          (p2, t2, 2) (t2, p3)        #    or (transition, place); the optional
                                      #    3rd element is the weight (default 1)

`#` starts a comment. Each keyword may be repeated; a line that does not
start with a keyword continues the previous one. Names may contain
letters, digits and underscores, and cannot start with a digit.

Parsing happens in two steps:
  1. read the file into declarations, each remembering its line number;
  2. turn the names into Place, Transition, Arc and Marking objects and
     build the PetriNet from them.
Step 2 checks the things a set would hide (a name or an arc given twice),
so that the error can point at the line.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from dataclasses import dataclass, field

from .net import Arc, FinalClause, InputArc, Marking, OutputArc, PetriNet, PetriNetError, Place, TokenConstraint, Transition

NAME = r"[A-Za-z_][A-Za-z0-9_]*"
NAME_RE = re.compile(NAME)
KEYWORD_RE = re.compile(r"^(places|transitions|initial|arcs|final|unrestricted\s+final|ctl)\s*:(.*)$")
ARC_RE = re.compile(rf"\(\s*({NAME})\s*,\s*({NAME})\s*(?:,\s*(\d+)\s*)?\)")
MARKING_RE = re.compile(rf"({NAME})\s*=\s*(\d+)")


def final_pattern(name: str) -> re.Pattern:
    return re.compile(rf"({name}(?:\s*\+\s*{name})*)\s*(>=|<=|=)\s*(\d+)(?=$|[\s,])")


FINAL_RE = final_pattern(NAME)
FinalEntry = tuple[int, TokenConstraint]


class ParseError(ValueError):
    def __init__(self, lineno: int, msg: str):
        super().__init__(f"line {lineno}: {msg}" if lineno else msg)
        self.lineno = lineno


@dataclass
class Declarations:
    """What the file says, before any checks. Each entry starts with its line number."""

    places: list[tuple[int, str]] = field(default_factory=list)               # (line, name)
    transitions: list[tuple[int, str]] = field(default_factory=list)          # (line, name)
    tokens: list[tuple[int, str, int]] = field(default_factory=list)          # (line, place, tokens)
    arcs: list[tuple[int, str, str, int]] = field(default_factory=list)       # (line, source, target, weight)
    finals: list[list[FinalEntry]] = field(default_factory=list)
    unrestricted_finals: list[list[FinalEntry]] = field(default_factory=list)
    ctl_properties: dict[str, str] = field(default_factory=dict)


def load(path: str) -> PetriNet:
    with open(path, encoding="utf-8") as f:
        return parse(f.read())


def parse(text: str) -> PetriNet:
    return build_net(read_declarations(text))


# --- step 2: declarations -> PetriNet --------------------------------------


def build_net(decl: Declarations) -> PetriNet:
    # Every declared name, looked up when reading the marking and the arcs.
    nodes: dict[str, Place | Transition] = {}

    places: set[Place] = set()
    for lineno, name in decl.places:
        _check_unused(name, nodes, lineno)
        place = Place(name)
        nodes[name] = place
        places.add(place)

    transitions: set[Transition] = set()
    for lineno, name in decl.transitions:
        _check_unused(name, nodes, lineno)
        transition = Transition(name)
        nodes[name] = transition
        transitions.add(transition)

    tokens: dict[Place, int] = {}
    for lineno, name, count in decl.tokens:
        place = nodes.get(name)
        if not isinstance(place, Place):
            raise ParseError(lineno, f"initial marking: {name!r} is not a declared place")
        if place in tokens:
            raise ParseError(lineno, f"initial marking for {name!r} given twice")
        tokens[place] = count

    arcs: set[Arc] = set()
    pairs_seen: set[tuple[str, str]] = set()
    for lineno, source, target, weight in decl.arcs:
        for name in (source, target):
            if name not in nodes:
                raise ParseError(lineno, f"arc ({source}, {target}): {name!r} is not a declared place or transition")
        if (source, target) in pairs_seen:
            raise ParseError(lineno, f"arc ({source}, {target}) given twice")
        pairs_seen.add((source, target))
        with _errors_at_line(lineno):
            arcs.add(_make_arc(nodes[source], nodes[target], weight, lineno))

    return PetriNet(
        places, transitions, arcs, Marking(tokens),
        final_clauses=[build_final_clause(entries, places, unrestricted)
                       for unrestricted, alternatives in ((False, decl.finals), (True, decl.unrestricted_finals))
                       for entries in alternatives],
        ctl_properties=decl.ctl_properties,
    )


def _make_arc(source: Place | Transition, target: Place | Transition, weight: int, lineno: int) -> Arc:
    """(place, transition) becomes an InputArc, (transition, place) an OutputArc."""
    if isinstance(source, Place) and isinstance(target, Transition):
        return InputArc(source, target, weight)
    if isinstance(source, Transition) and isinstance(target, Place):
        return OutputArc(source, target, weight)
    kind = "place" if isinstance(source, Place) else "transition"
    raise ParseError(
        lineno,
        f"arc ({source}, {target}) connects two {kind}s; arcs must go place->transition or transition->place",
    )


def _check_unused(name: str, nodes: dict[str, Place | Transition], lineno: int) -> None:
    if name in nodes:
        kind = "place" if isinstance(nodes[name], Place) else "transition"
        raise ParseError(lineno, f"{name!r} already declared as a {kind}")


@contextmanager
def _errors_at_line(lineno: int):
    """Turn a PetriNetError into a ParseError that points at the line."""
    try:
        yield
    except PetriNetError as e:
        raise ParseError(lineno, str(e)) from None


# --- step 1: text -> declarations -----------------------------------------


def read_declarations(text: str) -> Declarations:
    decl = Declarations()

    section = None
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue

        m = KEYWORD_RE.match(line)
        if m:
            section = " ".join(m.group(1).split())
            body = m.group(2)
            if section == "final":
                decl.finals.append([])
            elif section == "unrestricted final":
                decl.unrestricted_finals.append([])
        elif section is None:
            raise ParseError(lineno, f"expected 'places:', 'transitions:', 'initial:', 'arcs:', 'final:', 'unrestricted final:' or 'ctl:', got {line!r}")
        else:
            if section == "ctl":
                raise ParseError(lineno, "each CTL property must be a single 'ctl: name = formula' line")
            body = line  # continuation of the previous section

        if section == "ctl":
            read_ctl(body, lineno, decl.ctl_properties)
        elif section == "places":
            for name in _names(body, lineno):
                decl.places.append((lineno, name))
        elif section == "transitions":
            for name in _names(body, lineno):
                decl.transitions.append((lineno, name))
        elif section == "initial":
            for mm in _scan(body, MARKING_RE, lineno, "marking (expected place=N)"):
                decl.tokens.append((lineno, mm.group(1), int(mm.group(2))))
        elif section in ("final", "unrestricted final"):
            target = (decl.finals if section == "final" else decl.unrestricted_finals)[-1]
            target.extend(read_final_entries(body, FINAL_RE, lineno))
        else:  # arcs
            for mm in _scan(body, ARC_RE, lineno, "arc (expected (x, y) or (x, y, weight))"):
                weight = int(mm.group(3)) if mm.group(3) else 1
                decl.arcs.append((lineno, mm.group(1), mm.group(2), weight))

    return decl


def read_ctl(body: str, lineno: int, properties: dict[str, str]) -> None:
    declaration = re.fullmatch(rf"({NAME})\s*=\s*(.+)", body.strip())
    if declaration is None or ";" in body:
        raise ParseError(lineno, "expected 'ctl: name = formula' without ';'")
    name, formula = declaration.group(1), declaration.group(2).strip()
    if not formula:
        raise ParseError(lineno, "CTL formula cannot be empty")
    if name in properties:
        raise ParseError(lineno, f"CTL property {name!r} given twice")
    properties[name] = formula


def read_final_entries(body: str, pattern: re.Pattern, lineno: int) -> list[FinalEntry]:
    entries = []
    for m in _scan(body, pattern, lineno, "final constraint (expected a place or sum compared to a count)"):
        places = tuple(Place(p.strip()) for p in m[1].split("+"))
        with _errors_at_line(lineno):
            entries.append((lineno, TokenConstraint(places, m[2], int(m[3]))))
    return entries


def build_final_clause(entries: list[FinalEntry], places: set[Place], unrestricted: bool) -> FinalClause:
    seen = set()
    for lineno, constraint in entries:
        for p in constraint.places:
            if p not in places:
                raise ParseError(lineno, f"final marking: {p.name!r} is not a declared place")
        key = (frozenset(constraint.places), constraint.comparison)
        if key in seen:
            raise ParseError(lineno, f"final comparison on {' + '.join(map(str, constraint.places))} given twice")
        seen.add(key)
    return FinalClause(tuple(c for _, c in entries), unrestricted)


def _names(body: str, lineno: int) -> list[str]:
    """Split a list of names separated by spaces and/or commas."""
    names = []
    for name in re.split(r"[,\s]+", body.strip()):
        if not name:
            continue
        if not NAME_RE.fullmatch(name):
            raise ParseError(lineno, f"bad name {name!r}")
        names.append(name)
    return names


def _scan(body: str, pattern: re.Pattern, lineno: int, what: str) -> list[re.Match]:
    """Match `pattern` repeatedly over body, allowing only whitespace/commas between matches."""
    matches = []
    pos = 0
    for m in pattern.finditer(body):
        if body[pos:m.start()].strip(" \t,"):
            break
        matches.append(m)
        pos = m.end()
    rest = body[pos:].strip(" \t,")
    if rest:
        raise ParseError(lineno, f"bad {what} near {rest!r}")
    return matches
