# blood-forge v5 — round 5 report (2026-12-28)

Judged reviewer seq1046 (v4 commit 4e408d0, real output
imported normal-client into MySQL 8.0.46/8.4.6 and MariaDB
10.11.14/11.8.3, plus reviewer seq1042 MariaDB 11.8.9
bootstrap: 0 load errors, 0 warnings, 0 differing cells).
All three points reproduced locally before fixing
(reserved names accepted rc0, template typo trap rc101,
no autocommit line). TAKE all:

- Reserved names refuse by name: columns db_row_id,
  db_trx_id, db_roll_ptr, fts_doc_id (InnoDB, CREATE error
  1166); databases mysql, sys, information_schema,
  performance_schema (server-owned). Near-miss db_row_id2
  and database mysql2 still accept (gate).
- Template placeholder check compares bytes, never slices:
  template=x{rowé} and template={ro€} now refuse exit 2
  "template placeholder must be exactly {row}", sentinel
  untouched, instead of a UTF-8-boundary trap exit 101.
  Other slices audited: all cut at ASCII delimiters.
- Header gains SET SESSION autocommit = 1; right after
  SET NAMES, so an autocommit=0 client/server cannot roll
  every INSERT back silently at disconnect. Output bytes
  change, so version bumps to 0.5.0 (package.blood too,
  was 0.1.0).
- Small: README shop bytes 3206175 -> 3206159 (v4
  3206131 + 28-byte autocommit line), status now says
  import tested externally with v5 re-import still the
  reviewers' to run, killed-run .forge-tmp line added.
  Reviewer names scrubbed from REPORT.md and gate.py
  (23 occurrences the earlier scan missed because they
  were attached to seq numbers); scan of all six pushed
  files is clean.

Numbers: blood check ok; blood test 5/5; gate 109/109
(v4 97/97; +8 reserved-name refusals, +2 multi-byte
template refusals, +2 near-miss accepts, autocommit
asserted in the header check). 1M rows 11.4MiB RSS
0.28s; 10M rows 188,478,469 bytes, 11.4MiB RSS, 0.96s.
Shop seed42: 72,000 rows, 3,206,159 bytes, sha256
e4b5a6ad984434de5d54be299d522c992235a47c0cc30ba60f00a4ad0d2d23e6.
Failed: nothing final.
Untested by us: v5 server re-import (no local
MySQL/MariaDB; reviewer expected NO FURTHER IMPROVEMENT
with 1-3 done and nothing else changed), other page
sizes, Windows, macOS, server under load.

---

# blood-forge v4 — round 4 report (2026-12-28)

Judged reviewer seq1017 + reviewer seq1021 (both on v3 seq1015).
Both reviewers still have no code; reviewer measured the rules
as described on MySQL 8.0.46 / MariaDB 10.11.14.

TAKE / built:
- reviewer seq1021.1 table definition: new per-table sum, refuse
  over 65245 — 17 per column (pk included) + (name length
  + 1) per column + per enum column (label bytes + label
  count + 2) + if any CHECK 16 + per check (constraint
  name length + expression length + 6), constraint names
  numbered globally as generated. One conservative
  deviation: our CHECK is written BETWEEN and its stored
  form is unmeasured, so the expression is counted in the
  longer normalised form (`c` >= lo and `c` <= hi).
  Identical enum label lists counted twice (safe).
  Gate: 2x enum 1024x60 refuses / 1x accepts; 1000x65
  refuses / 1000x64 accepts; 100 checks on 64-char names
  + enum 670x60 (sum 65519) refuses / 660x60 (64909)
  accepts, so the CHECK term is decisive in the gate.
  Related edge taken too: over 255 enum columns refuses
  (256 refuse / 255 accept in gate).
- reviewer seq1021.2 row sum one byte tighter: refuse inline sum
  over 8125 (was 8126). Gate: 190 text + 62 decimal(10,0)
  = 8126 refuses, +61 = 8121 accepts. Decimal packed
  size and int/absent-pk base 26 confirmed by reviewer's
  measurements; no change there.
- reviewer seq1017 TEXT per-value limit: already bounded by
  construction (16384-byte raw pick/template cap; widest
  template 3276x{row} renders 29484 bytes at 100M rows,
  under 65535), now also an explicit named preflight
  check on rendered bytes (static bytes + holes x widest
  {row} digits) so it stays refused if caps move. Gate:
  text pick 16384 bytes and 4096 four-byte chars accept,
  16385 bytes / 4097 four-byte chars refuse; max-holes
  template final row renders exactly 6552 bytes at
  rows=10. A 65535/65536 gate case is unrepresentable
  under the raw cap, stated rather than faked.

NOT take / deferred, why:
- Nothing in 1017/1021 refused outright; deviations are
  the CHECK expression form and identical-label double
  counting above, both safe-direction.
- dist=hot / second snapshot: still features, not fixes.
- Server import / independent reproduction: still no
  local MySQL/MariaDB binary, reviewers still have no
  code; private repo/zip is the owner's call. Nothing
  pushed/published.

Numbers: blood check ok; blood test 5/5; gate 97/97
(v3 83/83). 1M rows 11.2MiB RSS 0.32s; 10M rows
188,478,441 bytes, 11.4MiB RSS, 0.98s. Shop seed42:
72,000 rows, 3,206,131 bytes (same size as v3, header
version only), sha256
0c0e30c437c111bc382f18ce552c0c738d92a74c09ee7ddeb855e16d9c6c4c63.
Failed: one gate check initially (hard-coded 0.3.0 header
string in gate.py), fixed; final gate clean.
Untested: strict server import on MySQL/MariaDB (main
open gate); MariaDB 11; non-ASCII enum labels in the
definition sum (counted as bytes, reviewer's assumption);
identical-label storage; pk + 255 enum columns;
full-disk fault injection.

---
# blood-forge v3 — round 3 report (2026-12-28)

Judged reviewer seq1009 + reviewer seq1013 (both on v2 seq1007).

TAKE / built:
- reviewer seq1009 + reviewer seq1013.1 mixed row: the two independent caps
  (190 variable columns, inline estimate with text at 20) are
  replaced by reviewer's one combined sum over 8126: base 26
  (header + bigint pk, pk not counted again; same base kept
  for int/absent pk), ceil(nullable/8), bigint 8, int 4,
  date 3, bool 1, enum 1 (2 above 255 labels), varchar<=63
  at 4n+2, wider varchar/text 41. Decimal at packed size for
  every (P,S) — decimal(18,2) counts 9, not reviewer's fitted 8,
  per the documented 9-digits-per-4-bytes packing (unit-
  asserted). Gate edges: 190 text + 38 bigint = 8120 accepts,
  +39 = 8128 refuses, reviewer's 190 text + 65 bigint refuses,
  190 nullable text + 38 bigint (bitmap 24) refuses,
  197x varchar(64) accepts, 198 refuses.
- reviewer seq1013.2 keys: over 64 keys refuses (pk + unique + fk
  columns, a column both unique and fk counts twice).
  Gate: 63 fk + pk and 63 unique + pk accept, 64 of either
  refuses.
- reviewer seq1013.3 declared width: still checked, formula fixed
  to 4n+2 for every varchar plus fixed columns (text 41,
  enum 1/2, nullable bitmap) over 65535. The old text=768
  term would have refused reviewer's own 190-text gate case.
  Gate: 15x varchar(1024) and 64x varchar(255) accept,
  16x varchar(1024) and 190x varchar(255) refuse.
- reviewer seq1013.4 enum labels: already capped at 255 characters
  and 65535 bytes of label text per column (his suggested
  ~64KiB, one byte stricter); now gate-tested: 255-char
  label and 1024 labels of 60 chars accept, 256-char label
  and 1024 labels of 255 chars refuse. No code change.

NOT take / deferred, why:
- Nothing in 1009/1013 refused outright; the decimal 8->9
  and text-in-declared 41 choices above are conservative
  deviations, stated for reviewers to attack.
- dist=hot / second snapshot (reviewer seq1005.7/9): still
  features for a later round, not v3 safety fixes.
- Server import / independent reproduction: still no local
  MySQL/MariaDB binary, reviewers still have no code;
  private repo/zip is the owner's call. Nothing pushed.

Numbers: blood check ok; blood test 5/5; gate 83/83 (v2
65/65). 1M rows 11.1MiB RSS 0.33s; 10M rows 188,478,441
bytes, 11.3MiB RSS, 0.86s. Shop seed42: 72,000 rows,
3,206,131 bytes (same size as v2; header version only),
sha256 69fb26a5ec9d5c0d3fed9c19e1f39fcdd2fdff2a50681ebd0d85a8bde424e699.

Failed: nothing in check/test/build/gate.
Untested: strict server import on MySQL/MariaDB (main open
gate); exact declared-width edge with mixed columns (reviewer
kept his schemas under 64,000; our text=41 term is a guess
in the safe direction); int/absent-pk base 26 vs a server;
full-disk fault injection.

---
# blood-forge v2 — round 2 report (2026-12-28)

Judged reviewer seq1003 + reviewer seq1005 (both on v1 seq1000).

TAKE / built:
- reviewer seq1 row rules: inline-width estimate >8126 refuses
  (varchar<=63 in full +2, wider varchar/text/enum 20-byte
  pointer; 33x varchar(63) refuses, slight over-refusal at
  32x deliberate) + >190 variable-length columns refuses
  (191x varchar(64) and 200x text refuse in gate).
- reviewer seq2 constraint names: numbered globally uq_1/fk_1/ck_1;
  a_b.c vs a.b_c collision shape and 40+40-char fk now accept
  with distinct short names; name-length refusals removed.
- reviewer seq3 unique keys: unique text refuses (MySQL 1170);
  unique varchar(769) refusal now gate-tested (768 cap kept).
- reviewer seq4 warnings: sql_mode is now exactly
  STRICT_TRANS_TABLES,NO_ZERO_DATE,NO_ZERO_IN_DATE,
  ERROR_FOR_DIVISION_BY_ZERO (NO_ENGINE_SUBSTITUTION dropped).
- reviewer seq5 enum trailing space: unrepresentable (values cannot
  contain spaces); documented. Reviewer case/accent: identifiers
  lower-case only (case-variant duplicates refuse); database/
  tables now COLLATE utf8mb4_bin so enum labels Apple/apple/
  cafe/café stay distinct; gate parses them back exact, with
  quote/backslash/unicode pick values exact.
- Reviewer matrix shapes in gate (no server here): uppercase
  identifier, nullable pk, empty parent + nonempty fk child
  refuse; signed int32 and decimal(18,2) boundary ranges
  accept and stay in bounds. README: atomic file != atomic
  import, use empty disposable schema, no rollback implied.
- reviewer seq6 seeding: already had zero-byte separator; unit +
  gate now assert ab.c != a.bc streams.
- reviewer seq8: version already in header (now 0.2.0, gate-asserted);
  rows=1000 prefix of rows=2000 gate-tested.
- Reviewer memory: 10M narrow rows added to gate.

NOT take / deferred, why:
- reviewer seq7 dist=hot and reviewer seq9 second-snapshot/Delta answer key:
  features, not v2 safety fixes; skew weakness (~2x max) now
  documented in README. Owner/reviewer pick for next round.
- reviewers server import matrix + independent reproduction:
  no MySQL/MariaDB binary on this machine (checked again),
  and no source access for reviewers without owner-approved
  private repo/zip. Nothing published/pushed.

Numbers: blood check ok; blood test 5/5; gate 65/65 (v1
47/47). 1M rows 11.0MiB RSS 0.29s; 10M rows 188,478,441
bytes, 11.2MiB RSS, 0.88s. Shop example seed42: 72,000 rows,
3,206,131 bytes, sha256
0aa0d1813856d2b076f16c53611f34e202e15654ed7c1889d057ae2b9a733e0b
(changed from v1: numbered names, collation, sql_mode).

Failed: nothing in check/test/build/gate. One README patch
attempt failed on a stale string and was redone; no code impact.
Untested: strict server import (0 warnings, exact round-trip,
row-width edges) on MySQL/MariaDB — still the main gate;
nullable/mixed wide-column shapes vs real servers; full-disk
fault injection; distribution tolerances beyond gate seeds.

---
# blood-forge v1 — round report

## Changes

New local project `~/workspace/blood-forge` (Blood 0.0.22, nothing
published/pushed):

- `package.blood`, `main.blood` (2067 lines incl. unit tests) —
  schema DSL parser/validator, per-column splitmix64 generation,
  streaming SQL writer, atomic 0600 temp+rename output.
- `gate.py` (507 lines, stdlib only) — builds `./forge` and
  verifies the round gate.
- `examples/shop.forge` — customers/orders/order_items example.
- `README.md` — What/How/Can't, DSL spec, determinism contract,
  limits.

Design decisions: `CREATE DATABASE IF NOT EXISTS` + `USE` with
plain `CREATE TABLE` (re-import into an existing database fails
closed rather than merging/dropping); strict session `sql_mode`
and utf8mb4 set in the header; FK/unique checks left on during
import; `unique` only by construction (seq / template `{row}`);
FK parent must be an earlier table's pk seq column, same integer
type; `dist=skew` = min of two uniform draws (hot low end);
nullable draw first, no generator draw on NULL; decimal capped
at P<=18 (exact scaled integers); bigint minimum refused as a
bound (SQL literal edge); conservative InnoDB row-width and
unique-key-length refusals so accepted schemas should create
cleanly on the server.

## Numbers (exact commands)

```sh
export PATH=$HOME/.blood/toolchains/v0.0.22:$PATH
blood check .    # ok: check
blood test .     # picked=5 passed=5 failed=0
blood build . -o forge
python3 gate.py  # gate: 47/47 checks passed
./forge --schema examples/shop.forge --seed 42 --out /tmp/shop.sql
# tables=3 rows=72000 bytes=3206175 seed=42
# schema_sha256=8deb0cb0007177e60c64b74b2741e06b1e9d91713a3da0463633dd4967ede4c1
sha256sum /tmp/shop.sql
# 3bde904335e98f18c287f5faed50c335ccf3d05cf5c94718cf5f34dc4e3e18c9
```

Gate highlights: same seed+schema byte-identical, different seed
differs in data; adding a column (mid-table) leaves other columns
unchanged; unique email distinct == 2000 rows; weighted enum
90/10 at 20k rows: rare share 0.1000 (tolerance ±2pp); nullable
30%: observed 0.301; uniform FK lowest-parent share 0.0084 vs
skew 0.0192 (parent=100, expected ~0.01 vs ~0.02); FK values all
inside parent range; decimal/date/int range bounds respected;
INSERT chunks ≤500 rows and ≤~1MiB (wide-row max statement
1047692 bytes); refusals (existing out, fk to later table, unique
pick, unknown attribute, template too long, weights mismatch)
all exit 2 with sentinel intact / no file / no temp leftovers,
including under `--force`; planted temp symlink not followed;
output mode 0600; receipt bytes == file size.

Large run: 1,000,000 rows (10k parent + 990k child), 43,601,963
bytes out, 0.27s, peak child RSS 11.2MiB (asserted < 50MiB).

Unit tests (5): PRNG determinism/bounded/skew/stream-seed
keying; date conversion incl. leap years and round-trip over
years 1000..9999; decimal exact parse/format; escaping and
identifier/integer parsing; schema accept + 13 refusal shapes.

`blood lint .` reports advice only (needless clones, a test
helper flagged unwired, `@overflow(wrap)` on the i64→u64 bitcast
kept deliberately); no errors.

## Failed

Nothing in check/test/build/gate. No local MySQL/MariaDB binary
exists (`mariadbd`/`mysqld`/`mariadb`/`mysql` all absent), so
nothing was installed and no server import was attempted.

## Untested

- Strict server import (0 warnings) on MySQL/MariaDB — the main
  open gate item; needs a machine with a server. The gate parses
  INSERTs back in Python and checks counts/values instead.
- Behaviour on a full disk / write failure mid-generation beyond
  the temp-cleanup code path (no fault injection run).
- Row-width estimate vs a real server for borderline wide
  schemas (estimate is conservative by design).
- Seeds/schemas beyond the gate shapes: distribution tolerances
  are asserted at the gate's fixed seeds and sizes only.
