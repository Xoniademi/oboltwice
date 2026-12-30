"""Reconcile stamps from a receiver against a closed batch of outbound attempts."""
import argparse
import csv
import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque

MAX_ROWS = 100_000
MAX_EDGES = 500_000
MAX_STEPS = 8_000_000


class Invalid(ValueError):
    """Only static messages and record numbers should enter logs."""


def rows(path, schema):
    """Strict, order-independent column contract. Records start at one."""
    fields = schema.split()
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if sorted(header) != sorted(fields):
            raise Invalid("expected exactly these columns: " + ", ".join(fields))
        indices = [header.index(name) for name in fields]
        for number, row in enumerate(reader, 1):
            if len(row) != len(fields) or any(
                not value or value.strip() != value or len(value) > 512
                or not value.isprintable() for value in row
            ):
                raise Invalid(f"invalid {fields[-1]} input at record {number}")
            yield number, tuple(row[i] for i in indices)


def arguments():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("attempts")
    p.add_argument("receipts")
    p.add_argument("--window-ms", type=int, required=True)
    p.add_argument("--skew-ms", type=int, default=0)
    p.add_argument("--explain", type=int, help="one-based attempt record")
    p.add_argument("--details", action="store_true", help="include sensitive IDs")
    return p


def records(path, kind):
    labels, seen, data = [], set(), []
    for i, (scope, label, match, stamp) in rows(path, f"scope {kind} token time_ms"):
        if i > MAX_ROWS:
            raise Invalid("row budget exceeded, partition by scope and token")
        if (scope, label) in seen:
            raise Invalid(f"duplicate scoped {kind} at record {i}")
        if not stamp.isascii() or not stamp.isdecimal() or len(stamp) > 16:
            raise Invalid(f"invalid time_ms in {kind} at record {i}")
        seen.add((scope, label))
        labels.append((scope, label))
        data.append(((scope, match), int(stamp)))
    return labels, data


def candidates(attempts, receipts, window, skew):
    groups = defaultdict(list)
    for a, (key, stamp) in enumerate(attempts):
        groups[key].append((stamp, a))
    for group in groups.values():
        group.sort()
    result, edges = [], 0
    for key, stamp in receipts:
        group = groups.get(key, [])
        lo = bisect_left(group, (stamp - window - skew, -1))
        hi = bisect_right(group, (stamp + skew, len(attempts)))
        edges += hi - lo
        if edges > MAX_EDGES:
            raise Invalid("candidate budget exceeded, narrow batches or improve tokens")
        result.append([a for _, a in group[lo:hi]])
    return result


def assign(graph, n, *, ban=None, pin=None, skip=None):
    """Find an injection from receipts into attempts or give a Hall witness."""
    owner = [None] * n
    pick = [None] * len(graph)
    if pin is not None:
        r, a = pin
        owner[a], pick[r] = r, a
    steps = 0
    for start in range(len(graph)):
        if pick[start] is not None:
            continue
        todo = deque([start])
        reached = {start}
        parent = {}
        free = None
        while todo and free is None:
            r = todo.popleft()
            for a in graph[r]:
                steps += 1
                if steps > MAX_STEPS:
                    raise Invalid("search budget exceeded, partition by scope and token")
                if a == skip or a in parent or (r, a) == ban or (pin and a == pin[1]):
                    continue
                parent[a] = r
                other = owner[a]
                if other is None:
                    free = a
                    break
                if other not in reached:
                    todo.append(other)
                    reached.add(other)
        if free is None:
            return None, (sorted(reached), sorted(parent))
        while free is not None:
            r = parent[free]
            owner[free] = r
            free, pick[r] = pick[r], free
    return pick, None


def components(adj, reverse):
    """Iterative Kosaraju keeps long alternating paths off the call stack."""
    order, seen = [], set()
    for root in range(len(adj)):
        if root in seen:
            continue
        stack = [(root, False)]
        while stack:
            v, done = stack.pop()
            if done:
                order.append(v)
            elif v not in seen:
                seen.add(v)
                stack.append((v, True))
                stack.extend((u, False) for u in adj[v] if u not in seen)
    label = [None] * len(adj)
    for root in reversed(order):
        if label[root] is not None:
            continue
        label[root] = root
        stack = [root]
        while stack:
            for u in reverse[stack.pop()]:
                if label[u] is None:
                    label[u] = root
                    stack.append(u)
    return label


def classify(graph, n, pick):
    # Matched edges point to attempts. Exchange along a cycle, or along
    # a path starting at a free attempt, preserves coverage of receipts.
    adj = [[] for _ in range(n + len(graph))]
    rev = [[] for _ in adj]
    for r, choices in enumerate(graph):
        for a in choices:
            x, y = (n+r, a) if pick[r] == a else (a, n+r)
            adj[x].append(y)
            rev[y].append(x)
    reachable = set(range(n)).difference(pick)
    stack = list(reachable)
    while stack:
        for u in adj[stack.pop()]:
            if u not in reachable:
                reachable.add(u)
                stack.append(u)
    label = components(adj, rev)
    possible = [[] for _ in range(n)]
    for r, choices in enumerate(graph):
        for a in choices:
            if pick[r] == a or a in reachable or label[a] == label[n+r]:
                possible[a].append(r)
    for a, options in enumerate(possible):
        if not options:
            status = "no_evidence"
        elif a in reachable:
            status = "possibly_covered"
        elif len(options) > 1:
            status = "covered_receipt_unknown"
        else:
            status = "unique"
        yield status, options


def explain(graph, n, pick, a, options, status):
    # Produce two complete assignments, displaying only the rows that change.
    if a not in pick:
        alt, _ = assign(graph, n, pin=(options[0], a))
    elif status == "possibly_covered":
        alt, _ = assign(graph, n, skip=a)
    else:
        alt, _ = assign(graph, n, ban=(pick.index(a), a))
    if alt is None:
        raise Invalid("inconsistent explanation")
    return [dict(receipt=r+1, allocation_A=x+1, allocation_B=y+1)
            for r, (x, y) in enumerate(zip(pick, alt)) if x != y]


def run(args):
    if not 0 <= args.skew_ms <= args.window_ms <= 10**15:
        raise Invalid("require 0 <= skew-ms <= window-ms <= 10^15")
    names, attempts = records(args.attempts, "attempt")
    ids, receipts = records(args.receipts, "receipt")
    n = len(attempts)
    if not n or (args.explain is not None and not 1 <= args.explain <= n):
        raise Invalid("empty attempts file or invalid attempt record")
    graph = candidates(attempts, receipts, args.window_ms, args.skew_ms)
    pick, conflict = assign(graph, n)
    report = dict(schema=1, attempts=n, receipts=len(receipts),
                  edges=sum(map(len, graph)), window_ms=args.window_ms,
                  skew_ms=args.skew_ms)
    if conflict:
        rs, aa = conflict
        report.update(status="inconsistent_batch", conflict=dict(
            receipt_records=[r+1 for r in rs], attempt_records=[a+1 for a in aa],
            shortfall=len(rs)-len(aa)))
        return report, 1
    counts, findings = Counter(), []
    for a, (status, options) in enumerate(classify(graph, n, pick)):
        counts[status] += 1
        item = dict(attempt_record=a+1, status=status,
                    possible_receipt_records=[r+1 for r in options])
        if args.details:
            item.update(scope=names[a][0], attempt=names[a][1],
                        possible_receipts=[ids[r][1] for r in options])
        if args.explain == a+1 and status in ("possibly_covered", "covered_receipt_unknown"):
            item["alternative"] = explain(graph, n, pick, a, options, status)
        findings.append(item)
    review = counts["unique"] != n
    report.update(counts=counts, findings=findings, status="review" if review else "unique")
    return report, int(review)


def main():
    parser = arguments()
    parser.add_argument("--version", action="version", version="%(prog)s 1.0.0")
    args = parser.parse_args()
    try:
        report, status = run(args)
        print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False), flush=True)
        return status
    except Invalid as error:
        parser.error(str(error))
    except (OSError, csv.Error, ValueError, OverflowError, RecursionError):
        parser.error("invalid or inaccessible input, database or output stream")


if __name__ == "__main__":
    raise SystemExit(main())
