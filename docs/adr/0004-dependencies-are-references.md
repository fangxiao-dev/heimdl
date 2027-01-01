# 0004. Record dependencies as references

Status: accepted, 2027-01-01

## Context

Dependencies were first written in words, such as "after the previous one". Once rows moved or a pull request closed, nobody could tell what was meant. Queue order was also written as a dependency, which produced long chains that did not exist.

## Decision

A wait on another task is stored as a reference to that task. Free text is only for things outside the board. Doing work one item at a time is not a dependency.

## Consequences

- Renaming and reordering cannot break a reference, and the board can tell when a wait is over.
- The dependency view is computed, so nobody has to maintain a diagram.
- Order of work needs its own home, which is outside the board. See [0005](0005-queue-is-separate-and-optional.md).
