# blood-forge

Status: experimental, import tested externally, not published.
The v4 output was imported with the normal client into MySQL
8.0.46 and 8.4.6 and MariaDB 10.11.14 and 11.8.3 (and into
MariaDB 11.8.9 in bootstrap mode): zero warnings, exact
round-trip values, including the shop example and hundreds of
random and size-limit schemas. v5 (this version) adds the
reserved-name refusals, the multi-byte template-typo refusal
and the `autocommit = 1` header line from that review; those
three fixes were reviewer-tested in scratch/edited form and
are gate-covered here, but a full v5 server re-import is
still the reviewers' to run.

## What

Generate a reproducible synthetic relational database (MySQL/MariaDB
SQL) from a schema file with explicit constraints — foreign keys,
uniqueness, weighted picks, skewed distributions, nullable fractions —
without any customer data. Every value derives from the schema and a
seed, so identical seed + identical schema bytes give byte-identical
output.

## How

```sh
export PATH=$HOME/.blood/toolchains/v0.0.22:$PATH
blood build . -o forge
./forge --schema examples/shop.forge --seed 42 --out shop.sql
# tables=3 rows=72000 bytes=3206159 seed=42 schema_sha256=8deb0c...
mysql < shop.sql        # import into a fresh database (see below)
python3 gate.py         # full verification gate
```

Exit 0 on success (receipt on stdout: tables/rows/bytes/seed/schema
sha256, no generated values). Exit 2 on any refusal or usage error
(named reason on stderr, nothing on stdout, nothing written, an
existing `--out` untouched). An existing `--out` refuses unless
`--force`; either way output is written to an exclusive 0600 temp
file beside `--out` and renamed into place only on full success, so
a refusal or a crash mid-generation never replaces or truncates the
destination. The output file itself is mode 0600. A run killed
mid-generation can leave its `.forge-tmp` temp file beside
`--out`; it is safe to delete.

The SQL header records the generator version, seed, and schema
sha256 (same seed + schema only promise same bytes for one
generator version). The script sets `SET SESSION autocommit = 1`
(so a client or server configured with `autocommit=0` cannot
silently roll every INSERT back at disconnect), `utf8mb4` with
`utf8mb4_bin` collation (enum labels and unique values differing
only by case or accent stay distinct and round-trip exactly,
instead of folding under a `_ci` collation — Forge does not mimic
a case-insensitive application collation) and the zero-warning
strict session `sql_mode`
(`STRICT_TRANS_TABLES,NO_ZERO_DATE,NO_ZERO_IN_DATE,ERROR_FOR_DIVISION_BY_ZERO`),
then `CREATE DATABASE IF NOT EXISTS` + `USE`, so it imports
self-contained into a fresh server. `CREATE TABLE` is deliberately
plain (no `IF NOT EXISTS`, no `DROP`): importing into a database
that already has these tables fails closed instead of silently
merging into or destroying existing data. Drop or rename the
database yourself if you want to re-import.

Atomic publication of the SQL **file** is not an atomic database
**import**: if an import fails part-way, earlier DDL/INSERTs are
not rolled back. Import into an empty, disposable database/schema
and discard it on failure; do not import over data you keep.

## Can't (v1, by design)

- No composite primary keys, unique keys, or foreign keys; at most
  one `pk` column per table, and it must be a `seq` integer.
- No forward or self-referencing FKs: the parent table must be
  declared earlier, and the FK must target its pk `seq` column with
  exactly the same integer type.
- `unique` only where distinctness holds by construction: `seq`, or
  `template` containing `{row}`. Unique `pick`/`range`/`fk` refuse.
  Unique `text` refuses (MySQL error 1170) and unique `varchar`
  over 768 chars refuses (InnoDB index-key limit at utf8mb4).
- No distributions beyond uniform, weighted pick/enum, and
  `dist=skew` (min of two uniform draws). No correlated columns, no
  realistic names/text, no timestamps, no blobs, no JSON.
- `decimal(P,S)` is capped at `P<=18` (exact scaled-integer
  generation, never float); `varchar(N)` at `N<=1024`; the bigint
  minimum value is refused as a range/seq bound (SQL literal edge).
- Identifiers are `[a-z_][a-z0-9_]*`, at most 64 characters.
  The InnoDB-reserved column names `db_row_id`, `db_trx_id`,
  `db_roll_ptr` and `fts_doc_id` refuse, as do the
  server-owned database names `mysql`, `sys`,
  `information_schema` and `performance_schema`.
- The local gate has no MySQL/MariaDB binary and parses the
  SQL back in Python; strict server import was verified
  externally (see Status). Other page sizes, Windows, macOS
  and a server under load are untested.

## Schema DSL

Line-based. `#` at line start or after whitespace starts a comment
(a `#` inside a value, e.g. `template=a#b`, is part of the value).
Values never contain spaces. Anything outside this grammar refuses
with a named reason.

```
database NAME

table NAME rows=N
  column NAME TYPE [attrs]
  ...
end
```

Exactly one `database` line, before any table. At least one table,
at least one column per table.

Types: `bigint`, `int`, `varchar(N)` (1..1024), `text`,
`decimal(P,S)` (1<=P<=18, 0<=S<=P), `date`, `bool`,
`enum(a,b,c)` (values: no quotes, backslash, backtick, parentheses;
at most 1024 values, 255 characters each, 65535 bytes total).

Every column needs exactly one explicit generator:

| generator | fits types | meaning |
|---|---|---|
| `seq` / `seq=START` | bigint, int | START, START+1, ... (default START=1) |
| `range=LO..HI` | bigint, int, decimal, date, bool | uniform in [LO,HI]; decimal bounds are decimal literals at the column scale, date bounds `YYYY-MM-DD`, bool bounds within 0..1 |
| `pick=a\|b\|c` | varchar, text | one of the values (non-empty, distinct, at most 1024) |
| `template=...{row}...` | varchar, text | `{row}` is the 1-based row number; no other placeholder |
| `fk=table.column` | bigint, int | a value from the parent pk seq range |
| (enum type itself) | enum | one of the enum values |

Attributes:

- `pk` — primary key; implies `seq` from 1 if no generator is
  given. Not nullable, bigint/int only, one per table.
- `unique` — unique key; only `seq` or `template` with `{row}`.
  (Nullable unique columns may repeat NULL, as in MySQL.)
- `nullable=PCT` — 0..100 percent of rows are NULL.
- `weights=w1,w2,...` — pick/enum only; count must match the value
  count, each 0..1000000000, sum > 0. A zero weight never appears.
- `dist=uniform|skew` — range/fk only. `skew` is mild by
  construction (hot end at most ~2x uniform; it will not produce
  the hot keys that stress a sort or join — a `dist=hot` mode is
  future work). `skew` is the min of two
  uniform draws: for a span of n, offset k has probability
  (2(n-k)-1)/n², so the lowest value takes ~2/n of rows (about
  double uniform) and the top value ~1/n². The hot end is the low
  end (for FKs, the earliest parent rows).

Attribute order does not matter. Duplicate attributes, unknown
attributes/directives/types, and generator/type mismatches refuse.

Validation also refuses, among others: duplicate tables/columns,
range LO>HI or out of type bounds (int is int32; decimal bounds
must fit the precision; dates must be real calendar dates, years
1000..9999), seq overflow past the type, pick/template values that
can exceed `varchar(N)` (counted in characters; template length
uses the widest `{row}` rendering), weights mismatch or zero sum,
FK to a later/missing table or a non-pk column, and an FK parent
with 0 rows when the child needs values (unless `nullable=100`).
Caps: schema file 4MiB, 256 tables, 256 columns/table, 100M
rows/table, 200M rows total, 1024 pick/enum values per column,
16384 bytes per pick/template value. Server-semantics refusals
(from reviewer measurements on MariaDB 10.11.14 / MySQL 8.0.46):
one combined inline row-size sum over 8125 bytes refuses — base
26 (row header plus a bigint primary key; the pk is not counted
again, and the same base is kept for an int or absent pk), plus
ceil(nullable columns/8), bigint 8, int 4, decimal at its packed
size (`decimal(18,2)` is 9), date 3, bool 1, enum 1 (2 above 255
labels), `varchar` up to 63 chars in full at utf8mb4 (4n+2, so
33x `varchar(63)` refuses and 32x is a deliberate slight
over-refusal), wider `varchar` and `text` 41 each. Mixed rows
are the point: bigint pk + 190 `text` + 38 `bigint` sums to 8120
and accepts, +39 sums to 8128 and refuses, as does the
190-text + 65-bigint shape that two independent caps admitted;
the 8126 sum itself (190 `text` + 62 `decimal(10,0)`) also
fails on both servers and refuses, 61 decimals (8121) accepts.
Separately, declared row width over 65535 bytes refuses (4n+2
for every `varchar` plus the fixed columns, `text` at 41, enum
1/2, nullable bitmap; 16x `varchar(1024)` and 190x
`varchar(255)` refuse, 15x and 64x accept). Over 64 keys refuses
(primary key plus unique and foreign-key columns; both servers
allow 64 indexes per table, and a column both unique and fk
counts twice). Unique `text` / unique `varchar` over 768
refuses, as do enum labels over 255 characters or over 65535
bytes of label text in one column. A table-definition sum
over 65245 bytes refuses (MariaDB keeps column names, enum
labels and CHECK texts in one ~64KiB definition and refuses
at CREATE with error 1117; MySQL accepted every measured
case): 17 per column plus name length + 1, plus per enum
column label bytes + label count + 2, plus if any CHECK
16 + per check (constraint name + expression + 6), the
expression counted in the longer normalised two-sided form
(MariaDB in fact stores the written `BETWEEN` as written, so
this over-counts by 5 bytes per check — safe, kept).
So two enum columns of 1024 labels x 60 chars refuse while
one accepts, and 1000 labels x 65 refuse while x 64 accept.
Over 255 enum columns also refuses. Identical enum label
lists in two columns are counted twice, although MariaDB
stores an identical list once — so several columns sharing
one long status list may be refused although they would
load (safe over-refusal).
`text` values are capped well under the 65535-byte TEXT
per-value limit by construction (16384-byte raw pick/template
cap; the widest template, 3276 x `{row}`, renders 29484 bytes
at the 100M-row cap), and the rendered byte size is also
checked explicitly as a named preflight refusal. Identifiers are lower-case only, so case-variant duplicate
tables/columns refuse at parse; enum/pick/template values cannot
contain spaces, so a trailing-space enum label (which servers
silently trim) is unrepresentable. Constraint names are numbered
globally in declaration order (`uq_1`, `fk_1`, `ck_1`), never
built from table/column names, so they cannot collide
(`a_b.c` vs `a.b_c`) or pass 64 characters.

## Determinism contract

- Same seed + same schema bytes → byte-identical output, header
  included. The header carries the schema sha256, so any schema
  edit (even a comment) changes the header; generated data depends
  only on the parsed schema and seed.
- Each column draws from its own splitmix64 stream seeded by
  FNV-1a over (seed as 8 little-endian bytes, table name, one zero
  byte, column name), splitmix-finalised. Adding, removing, or
  reordering other columns or tables does not change a column's
  values; renaming a table or column does.
- Draw order per column per row: first the nullable draw when
  `nullable>0` (`bounded(100) < PCT` means NULL, and then no
  generator draw happens); then the generator draw(s) — one bounded
  draw for uniform range/fk/pick/enum, two for `dist=skew`, none
  for `seq`/`template`. Bounded sampling is rejection-based
  (draws below 2⁶⁴ mod n are discarded), so there is no modulo
  bias; `bounded(1)` still consumes one draw.
- Raising `rows=` leaves the existing rows unchanged (prefix
  stability), except where an FK parent's row count moved.
- `nullable=0` and `dist=uniform` are identical to omitting them.
  Equal `weights=` are not identical to omitting weights (the draw
  is over the weight total).

## Output shape

All `CREATE TABLE`s first (backticked identifiers, `NOT NULL`
unless `nullable>0`, `PRIMARY KEY`, `UNIQUE KEY uq_<n>`,
`CONSTRAINT fk_<n> FOREIGN KEY ... REFERENCES ...`,
`CHECK` bounds `ck_<n>` for range columns (numbered globally in
declaration order), native `ENUM`, `BOOLEAN`, InnoDB, utf8mb4 /
utf8mb4_bin, then extended `INSERT`s in
table order, chunked to at most 500 rows and ~1MiB per statement
(a single row larger than that forms its own statement). Foreign
key and unique checks are left on during import: parents are
created and filled before children, so the constraints prove
themselves. Strings are escaped with `''` doubling and `\\`; the
session `sql_mode` set in the header has no
`NO_BACKSLASH_ESCAPES`, so both read back exactly. Decimals are
formatted from scaled integers, dates as ISO `YYYY-MM-DD`.

Memory is O(schema + one rendered row + write buffer), independent
of row count: the gate's 1M- and 10M-row runs both peak at
~11MiB RSS.

## Files

- `main.blood` — the whole generator, with unit tests
  (`blood test .`).
- `gate.py` — stdlib-only verification gate; builds `./forge`,
  then checks determinism, column-stream independence,
  distributions, refusals/atomicity, server-semantics shapes,
  and 1M/10M-row memory.
- `examples/shop.forge` — customers/orders/order_items with FKs,
  unique email template, weighted enums, skew FKs, nullable,
  decimal and date columns.
