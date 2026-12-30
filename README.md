# ObolTwice

**One receipt. Two timed-out requests. Which one would you retry?**

by [XoniAdemi](https://github.com/XoniAdemi) · Python 3.11+ · MIT

Dispatch sent a loading instruction twice. The receiver logged one acceptance but dropped the request IDs. Either send could explain it. Matching the nearest timestamp would produce a neat report and a fairly dangerous guess.

ObolTwice lists every receipt each send could own while still accounting for **all** receipts in the batch. It never contacts the receiver or sends a retry.

## See both explanations

```sh
python3 oboltwice.py examples/attempts.csv examples/receipts.csv --window-ms 100 --explain 1
```

Exit 1 is expected. In allocation A, receipt 1 belongs to send A. In allocation B it belongs to send B. Both fit the same clock limits. Scroll to attempts 3 and 4. Both must have receipts, even though nobody can say which receipt goes with which send.

Try an impossible batch too.

```sh
python3 oboltwice.py examples/attempts.csv examples/conflict.csv --window-ms 100
```

Two receipts can only belong to attempt 6. The report gives the conflicting record numbers and the shortfall. Check for duplicate receipts, missing attempts or an incorrect time window before trusting any assignment.

For a clean batch with one send and one matching receipt, expect exit 0.

```sh
python3 oboltwice.py examples/single-send.csv examples/single-receipt.csv --window-ms 100
```

## Input contract

Use one closed batch. Every receipt must belong to one exported attempt and each attempt may produce at most one receipt. Deduplicate receiver events with a trusted event ID before export. Batching, fan-out, acknowledgements covering several retries, and shared idempotency receipts can violate this model. Use exact correlation IDs where available.

- Sender CSV has `scope,attempt,token,time_ms`. Each attempt is a distinct transmission.
- Receiver CSV has `scope,receipt,token,time_ms`. Each row is one observed acceptance.
- Use the same scope on both sides, for example the tenant and destination together. Keep identifiers unique within their scope. A token is a shared business discriminator such as an opaque load reference plus operation and version. It may repeat. Exclude credentials and raw payloads.
- Use integer Unix milliseconds of 1 to 16 digits. The two records can match if their scope and token agree and the receiver time minus sender time is between `-skew` and `window + skew` inclusive. Set `--window-ms` from a defensible upper bound on delivery and acceptance latency. `--skew-ms` defaults to zero and may be at most the window.

Allow for events crossing the batch boundary. Export every competing attempt. A missing competitor can make a shaky match look certain. An empty receipt file with a header is allowed. Attempts must be nonempty.

## Decisions

Record numbers start at 1 after the header. JSON lists all possible receipt records per attempt. Use `--details` only in a private terminal to include identifiers.

- `unique` means the same receipt belongs to this attempt in every valid assignment.
- `covered_receipt_unknown` means a receipt always belongs to it, but the receipt can change.
- `possibly_covered` means it has a receipt in one valid assignment and none in another.
- `no_evidence` means no supplied receipt can be assigned to this attempt.
- `inconsistent_batch` means the evidence cannot fit this model. No attempt verdicts are issued.

Exit 0 requires a unique receipt for every attempt. Exit 1 calls for investigation. Exit 2 indicates invalid input, a resource limit or an I/O failure. Treat any other nonzero exit as an error. Missing evidence never authorises a retry. Check authoritative downstream state and use the receiver's idempotency contract. An acceptance receipt alone says nothing about completion of the work.

## How the result is checked

First find a matching that covers every receipt. If that fails, the failed search exposes a set of receipts with too few neighbouring attempts. This is a witness to Hall's marriage theorem.

Direct matched edges from receipt to attempt and all others the opposite way. A spare attempt can start an alternating path. A cycle can exchange assignments even without a spare. Reachability and strongly connected components identify every possible pairing. For `--explain N` the solver constructs a second assignment, showing just the changed rows for the ambiguous attempt. With uncertain coverage one assignment leaves N uncovered.

The tests compare results, witnesses and alternative assignments to exhaustive enumeration on all 69,632 labelled graphs with four attempts and either three or four receipts. The production solver uses augmenting paths. The cap is 100,000 records per file, 500,000 candidate edges and 8 million edge visits per matching search. Partition large runs by complete scope and token groups. Splitting a group by time can discard competing edges.

[An obol paid the ferryman](https://www.metmuseum.org/art/collection/search/848360). One crossing should cost one coin.

## Installation and testing

The single file `oboltwice.py` runs with the Python standard library. For a command on your PATH, use a virtual environment and run the following in this directory.

```sh
python3 -m pip install .
oboltwice --version
python3 -m unittest discover -s tests -v
```

CSV files must have exactly the named columns in any order. Use UTF-8, with an optional BOM. Values are case-sensitive printable strings of 1 to 512 characters without surrounding whitespace. More specific field limits above take precedence. Use controlled local exports, protect the reports and keep raw data out of source control. Run on a host with appropriate disk, memory and time limits. The program makes no network requests.
