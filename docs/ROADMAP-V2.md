# Roadmap: v2 (NOT BUILT)

**Status: NOT BUILT.** This page is a plan. Nothing on it runs today. v1 continues unchanged.

## The idea

v2 is a model, hosted on a GPU, that answers live queries. It sits on top of the released table. It does not replace it.

- **The table stays the floor.** It is instant and gives the same answer every time.
- **The model handles what the table cannot:**
  - pairs that have no row in the table;
  - patient context such as kidney function, QTc, age, dose and route;
  - combinations of three or more drugs;
  - a plain-language explanation of an alert.
- **Model output is labelled as a model opinion.**
- **The model may raise an alert. It may never lower a signed grade.**
- **What the model finds goes back into the table after a physician reviews it.**

## What v1 already keeps ready

None of this costs v1 users anything. It is there so v2 needs no breaking change.

1. The answer has an `advisories` array. It is always empty in v1. v2 can add items with `source` and `reviewed` fields.
2. The request accepts a `context` object (age, sex, kidney function, QTc, pregnancy, doses, routes). v1 ignores it. The request log records only whether it was present.
3. The request log keeps, for each call, the unresolved names and the drug pairs that had no table row. That is v2's priority list.
4. Every answer carries `table_version` and `engine_version`.
5. Each table release has a full training export as a separate release asset.

## What you can do now

Send `context` if you have it. It changes nothing today. Clients that already send it will not need to change when v2 arrives.

See [API.md](API.md) for the fields.

## Planned additions to v1

These are additions to v1. They do not change what v1 callers already send or receive. None of them is built in service version `ddi-api-1.0.0`. Items 2 and 3 are planned for a later version. Item 1 is **v1.x**: it has no release number yet.

1. **(v1.x) A native Go client and library**, for teams with Go monorepos. It would read the same table file and give the same answers as the service. Until then, use the service, the container, the Python library or the `ddi-check` command. The file layout is in [TABLE.md](TABLE.md).
2. **(planned for a later version) `new_items` and `active_items` mode.** Send the new orders and the active orders separately. The answer holds only pairs that involve a new order. Lines that could not be matched are still listed for every line, because an unmatched active line, or one with no interaction data, means the new order was not checked against it. Until it ships, filter by `line_id` (see [examples/INPATIENT.md](examples/INPATIENT.md)).
3. **(planned for a later version) An item `group` label.** A short optional text on each line, such as `home` or `discharge`. It is passed through and does not change the check. It helps when two lists are merged, for example at discharge.
