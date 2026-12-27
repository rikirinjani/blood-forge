#!/usr/bin/env python3
"""Gate for blood-forge v5. Stdlib only.

Builds ./forge with Blood 0.0.22, then verifies determinism,
column-stream independence, FK/unique/range/nullable/weighted
distributions, refusals and atomicity, SQL sanity by parsing
the INSERTs back, and bounded memory on 1M- and 10M-row runs, and the
server-semantics refusals (combined inline row-size sum,
declared row width, 64-key cap, enum label caps, table
definition sum, TEXT per-value byte cap, unique text,
numbered constraints, binary collation, InnoDB-reserved
column names, server-owned database names, multi-byte
template typos refusing instead of trapping, and the
autocommit=1 header line).
Strict server import was verified externally on real
MySQL/MariaDB servers; this gate still parses SQL back in
Python and states local server absence plainly.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FORGE = ROOT / "forge"
CHECKS = 0
FAILURES = []


def check(cond, label, detail=""):
    global CHECKS
    CHECKS += 1
    if cond:
        print(f"PASS {label}" + (f" ({detail})" if detail else ""))
    else:
        FAILURES.append(label)
        print(f"FAIL {label}" + (f" ({detail})" if detail else ""))


def blood_env():
    env = dict(os.environ)
    toolchain = Path.home() / ".blood" / "toolchains" / "v0.0.22"
    if toolchain.is_dir():
        env["PATH"] = str(toolchain) + os.pathsep + env.get("PATH", "")
    return env


def run(cmd, cwd=ROOT, env=None):
    return subprocess.run(cmd, cwd=cwd, env=env or blood_env(),
                          capture_output=True, text=True)


def forge(schema_text, seed, out, workdir, force=False, name="schema.forge"):
    schema = Path(workdir) / name
    schema.write_text(schema_text)
    cmd = [str(FORGE), "--schema", str(schema), "--seed", str(seed),
           "--out", str(out)]
    if force:
        cmd.append("--force")
    return run(cmd, cwd=workdir)


# ---- minimal SQL INSERT parser (values forge can emit) ----

def parse_inserts(sql):
    """Return {table: (cols, [row tuples], [rows per statement])}."""
    tables = {}
    for m in re.finditer(
            r"INSERT INTO `([a-z0-9_]+)` \(([^)]*)\) VALUES\n(.*?);\n",
            sql, re.S):
        table, colspec, body = m.group(1), m.group(2), m.group(3)
        cols = [c.strip().strip("`") for c in colspec.split(",")]
        rows = parse_tuples(body)
        entry = tables.setdefault(table, (cols, [], []))
        assert entry[0] == cols, f"column list changed for {table}"
        entry[1].extend(rows)
        entry[2].append(len(rows))
    return tables


def parse_tuples(body):
    rows, i, n = [], 0, len(body)
    while i < n:
        if body[i] in " \n,":
            i += 1
            continue
        assert body[i] == "(", f"expected ( at {i}: {body[i:i+40]!r}"
        i += 1
        row = []
        while True:
            while body[i] == " ":
                i += 1
            if body.startswith("NULL", i):
                row.append(None)
                i += 4
            elif body[i] == "'":
                i += 1
                chars = []
                while True:
                    c = body[i]
                    if c == "\\":
                        chars.append(body[i + 1])
                        i += 2
                    elif c == "'":
                        if i + 1 < n and body[i + 1] == "'":
                            chars.append("'")
                            i += 2
                        else:
                            i += 1
                            break
                    else:
                        chars.append(c)
                        i += 1
                row.append("".join(chars))
            else:
                j = i
                while j < n and body[j] not in ",)":
                    j += 1
                row.append(body[i:j].strip())
                i = j
            while body[i] == " ":
                i += 1
            if body[i] == ",":
                i += 1
                continue
            assert body[i] == ")", f"expected ) at {i}"
            i += 1
            break
        rows.append(tuple(row))
    return rows


SHOP_LIKE = """\
database gate_db
table customers rows=2000
  column id bigint pk
  column email varchar(120) unique template=user{row}@example.test
  column segment enum(free,pro) weights=90,10
  column balance decimal(12,2) range=0.00..5000.00
  column created_on date range=2023-01-01..2025-12-31
  column score int range=5..9
  column note varchar(50) nullable=30 template=note-{row}
end
table orders rows=20000
  column id bigint pk
  column customer_id bigint fk=customers.id dist=skew
  column total decimal(10,2) range=1.00..999.99
end
"""


def main():
    # ---- build ----
    r = run(["blood", "check", "."])
    check(r.returncode == 0, "blood check", (r.stdout + r.stderr).strip())
    r = run(["blood", "test", "."])
    m = re.search(r"passed=(\d+) failed=(\d+)", r.stdout + r.stderr)
    check(r.returncode == 0 and m and m.group(2) == "0",
          "blood test", (r.stdout + r.stderr).strip().splitlines()[-1]
          if (r.stdout + r.stderr).strip() else "")
    r = run(["blood", "build", ".", "-o", "forge"])
    check(r.returncode == 0 and FORGE.exists(), "blood build",
          (r.stdout + r.stderr).strip())

    with tempfile.TemporaryDirectory(prefix="forge-gate-") as td:
        td = Path(td)

        def no_temps(label):
            leftovers = sorted(p.name for p in td.glob("*.forge-tmp*"))
            check(not leftovers, f"no temp files after {label}",
                  ",".join(leftovers))

        # ---- determinism ----
        out1, out2, out3 = td / "a.sql", td / "b.sql", td / "c.sql"
        r1 = forge(SHOP_LIKE, 42, out1, td)
        r2 = forge(SHOP_LIKE, 42, out2, td)
        r3 = forge(SHOP_LIKE, 43, out3, td)
        check(r1.returncode == 0, "example run exit 0", r1.stderr.strip())
        check(re.fullmatch(
            r"tables=2 rows=22000 bytes=\d+ seed=42 "
            r"schema_sha256=[0-9a-f]{64}\n", r1.stdout) is not None,
            "receipt shape", r1.stdout.strip())
        sql1 = out1.read_bytes()
        check(sql1 == out2.read_bytes(),
              "same seed+schema byte-identical",
              hashlib.sha256(sql1).hexdigest())
        body1 = sql1.split(b"VALUES", 1)[1]
        body3 = out3.read_bytes().split(b"VALUES", 1)[1]
        check(body1 != body3, "different seed differs in data")
        check(oct(out1.stat().st_mode & 0o777) == "0o600",
              "output mode 0600", oct(out1.stat().st_mode & 0o777))
        no_temps("successful runs")

        sql = sql1.decode()
        check("seed=42" in sql.splitlines()[0]
              and "schema_sha256=" in sql.splitlines()[0]
              and "blood-forge 0.5.0" in sql.splitlines()[0],
              "header carries version, seed and schema sha256",
              sql.splitlines()[0])
        check("SET SESSION autocommit = 1;\n" in sql
              and sql.index("SET NAMES utf8mb4;")
              < sql.index("SET SESSION autocommit = 1;")
              < sql.index("CREATE DATABASE")
              and "sql_mode = 'STRICT_TRANS_TABLES,NO_ZERO_DATE,"
              "NO_ZERO_IN_DATE,ERROR_FOR_DIVISION_BY_ZERO'" in sql
              and "COLLATE utf8mb4_bin" in sql
              and "UNIQUE KEY `uq_1`" in sql
              and "CONSTRAINT `fk_1`" in sql
              and "CONSTRAINT `ck_1`" in sql,
              "autocommit=1, zero-warning sql_mode, utf8mb4_bin, numbered constraints")
        tables = parse_inserts(sql)
        check(len(tables["customers"][1]) == 2000
              and len(tables["orders"][1]) == 20000,
              "INSERT row counts match rows=")
        check(all(n <= 500 for _, _, stmts in tables.values()
                  for n in stmts),
              "INSERT chunks <=500 rows",
              str({t: max(s) for t, (_, _, s) in tables.items()}))

        cust = tables["customers"][1]
        emails = [row[1] for row in cust]
        check(len(set(emails)) == 2000, "unique email distinct == rows")
        balances = [Decimal(row[3]) for row in cust]
        check(all(Decimal("0.00") <= b <= Decimal("5000.00")
                  for b in balances), "decimal range bounds respected")
        check(all("2023-01-01" <= row[4] <= "2025-12-31"
                  for row in cust), "date range bounds respected")
        scores = Counter(int(row[5]) for row in cust)
        check(set(scores) == {5, 6, 7, 8, 9},
              "int range bounds respected, all values appear",
              str(sorted(scores.items())))
        nulls = sum(1 for row in cust if row[6] is None)
        frac = nulls / len(cust)
        check(abs(frac - 0.30) <= 0.02, "nullable fraction within 2pp",
              f"{frac:.3f} vs 0.30")

        orders = tables["orders"][1]
        fk = [int(row[1]) for row in orders]
        check(all(1 <= v <= 2000 for v in fk),
              "FK values all inside parent seq range")
        top_share = Counter(fk)[1] / len(fk)
        # skew over n=2000: P(lowest) = (2n-1)/n^2 ~= 0.001
        check(0.0004 <= top_share <= 0.0018,
              "skew lowest-parent share near 2/n",
              f"{top_share:.5f} vs ~0.00100")

        # ---- skew vs uniform, small parent for a clear signal ----
        def fk_schema(dist):
            return f"""\
database gate_db
table parent rows=100
  column id bigint pk
end
table child rows=20000
  column id bigint pk
  column parent_id bigint fk=parent.id dist={dist}
end
"""
        shares = {}
        for dist in ("uniform", "skew"):
            out = td / f"{dist}.sql"
            r = forge(fk_schema(dist), 7, out, td,
                      name=f"{dist}.forge")
            assert r.returncode == 0, r.stderr
            rows = parse_inserts(out.read_text())["child"][1]
            shares[dist] = Counter(int(row[1]) for row in rows)[1] \
                / len(rows)
        check(0.006 <= shares["uniform"] <= 0.014,
              "uniform FK lowest share near 1/100",
              f"{shares['uniform']:.4f}")
        check(0.014 <= shares["skew"] <= 0.026,
              "skew FK lowest share near 2/100",
              f"{shares['skew']:.4f}")
        check(shares["skew"] > shares["uniform"] * 1.4,
              "skew concentrates vs uniform")

        # ---- weighted enum 90/10 at 20k rows ----
        wschema = """\
database gate_db
table t rows=20000
  column id bigint pk
  column kind enum(common,rare) weights=90,10
end
"""
        out = td / "weighted.sql"
        r = forge(wschema, 99, out, td, name="weighted.forge")
        assert r.returncode == 0, r.stderr
        kinds = Counter(row[1] for row in
                        parse_inserts(out.read_text())["t"][1])
        rare = kinds["rare"] / 20000
        check(abs(rare - 0.10) <= 0.02,
              "weighted enum 90/10 within 2pp at 20k rows",
              f"rare={rare:.4f}")

        # ---- adding a column leaves other columns unchanged ----
        base = """\
database gate_db
table t rows=500
  column id bigint pk
  column email varchar(60) unique template=u{row}@x.test
  column score int range=0..1000000
  column kind enum(a,b,c) weights=5,3,2
end
"""
        extended = """\
database gate_db
table t rows=500
  column id bigint pk
  column extra int range=0..1000000
  column email varchar(60) unique template=u{row}@x.test
  column score int range=0..1000000
  column kind enum(a,b,c) weights=5,3,2
end
"""
        outs = []
        for label, text in (("base", base), ("extended", extended)):
            out = td / f"{label}.sql"
            r = forge(text, 1234, out, td, name=f"{label}.forge")
            assert r.returncode == 0, r.stderr
            outs.append(parse_inserts(out.read_text())["t"])
        (cols_a, rows_a, _), (cols_b, rows_b, _) = outs
        same = all(
            all(row_a[cols_a.index(c)] == row_b[cols_b.index(c)]
                for c in cols_a)
            for row_a, row_b in zip(rows_a, rows_b))
        check(same, "adding a column leaves other columns unchanged")

        # ---- refusals: exit 2, sentinel untouched / no file ----
        sentinel = td / "sentinel.sql"
        sentinel.write_text("SENTINEL\n")
        r = forge(SHOP_LIKE, 42, sentinel, td)
        check(r.returncode == 2 and sentinel.read_text() == "SENTINEL\n"
              and r.stdout == "",
              "existing --out without --force refuses, sentinel intact",
              r.stderr.strip())
        r = forge(SHOP_LIKE, 42, sentinel, td, force=True)
        check(r.returncode == 0
              and sentinel.read_text() != "SENTINEL\n",
              "--force replaces existing --out")
        sentinel.write_text("SENTINEL\n")
        bad_schema = "database d\ntable t rows=1\n" \
                     "  column id bigint pk nope\nend\n"
        r = forge(bad_schema, 42, sentinel, td, force=True,
                  name="bad.forge")
        check(r.returncode == 2 and sentinel.read_text() == "SENTINEL\n",
              "refusal with --force leaves existing --out untouched",
              r.stderr.strip())
        no_temps("refusals with sentinel")

        refusal_cases = {
            "fk to later table": """\
database d
table a rows=10
  column id bigint pk
  column b_id bigint fk=b.id
end
table b rows=10
  column id bigint pk
end
""",
            "unique pick": """\
database d
table t rows=10
  column id bigint pk
  column c varchar(9) unique pick=a|b
end
""",
            "unknown attribute": """\
database d
table t rows=10
  column id bigint pk sparkly
end
""",
            "template too long": """\
database d
table t rows=100000
  column id bigint pk
  column c varchar(5) template=user{row}
end
""",
            "33x varchar(63) inline row width": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column c{i} varchar(63) pick=x\n"
                    for i in range(33)) + "end\n"),
            "198 varchar(64) columns (inline sum)": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column c{i} varchar(64) pick=x\n"
                    for i in range(198)) + "end\n"),
            "200 text columns": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column c{i} text pick=x\n"
                    for i in range(200)) + "end\n"),
            # reviewers mixed row: 26 + 190*41 + 65*8 = 8336
            "190 text + 65 bigint mixed row": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column t{i} text pick="
                    + "x" * 40 + "\n" for i in range(190))
                + "".join(
                    f"  column b{i} bigint range=0..9\n"
                    for i in range(65)) + "end\n"),
            # Reviewer gate edge, over side: 26+190*41+39*8=8128
            "190 text + 39 bigint (inline sum 8128)": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column t{i} text pick=x\n"
                    for i in range(190)) + "".join(
                    f"  column b{i} bigint range=0..9\n"
                    for i in range(39)) + "end\n"),
            # nullable bitmap: 26+24+190*41+38*8 = 8144
            "190 nullable text + 38 bigint": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column t{i} text nullable=50 pick=x\n"
                    for i in range(190)) + "".join(
                    f"  column b{i} bigint range=0..9\n"
                    for i in range(38)) + "end\n"),
            "16x varchar(1024) declared width": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column c{i} varchar(1024) pick=x\n"
                    for i in range(16)) + "end\n"),
            "190x varchar(255) declared width": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column c{i} varchar(255) pick=x\n"
                    for i in range(190)) + "end\n"),
            "64 fk columns + pk (65 keys)": (
                "database d\ntable p rows=10\n"
                "  column id bigint pk\nend\n"
                "table t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column f{i} bigint fk=p.id\n"
                    for i in range(64)) + "end\n"),
            "64 unique columns + pk (65 keys)": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column u{i} bigint unique seq\n"
                    for i in range(64)) + "end\n"),
            "enum label 256 characters": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n"
                "  column c enum(" + "x" * 256 + ",y)\nend\n"),
            "enum 1024 labels of 255 chars": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n"
                "  column c enum(" + ",".join(
                    f"{i:04d}" + "x" * 251
                    for i in range(1024)) + ")\nend\n"),
            # reviewer seq1021.2: inline sum exactly 8126 fails both
            # servers; 26+190*41+62*5=8126 (decimal(10,0)=5)
            "190 text + 62 decimal(10,0) (inline sum 8126)": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column t{i} text pick=x\n"
                    for i in range(190)) + "".join(
                    f"  column d{i} decimal(10,0) range=0..9\n"
                    for i in range(62)) + "end\n"),
            # reviewer seq1021.1 table definition over 65245
            "2 enum columns 1024 labels of 60 chars": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    f"  column c{i} enum(" + ",".join(
                        f"{j:04d}" + "x" * 56
                        for j in range(1024)) + ")\n"
                    for i in range(2)) + "end\n"),
            "enum 1000 labels of 65 chars": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n"
                "  column c enum(" + ",".join(
                    f"{j:04d}" + "x" * 61
                    for j in range(1000)) + ")\nend\n"),
            "256 enum columns": (
                "database d\ntable t rows=1\n" + "".join(
                    f"  column c{i} enum(a{i},b{i})\n"
                    for i in range(256)) + "end\n"),
            # CHECK texts count toward the definition sum:
            # 100 checks on 64-char names + enum 670x60 = 65519
            "100 long-name checks + enum 670x60 definition": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n" + "".join(
                    "  column " + f"c{i}" + "x" * (64 - len(f"c{i}"))
                    + " bigint range=0..1000000\n"
                    for i in range(100))
                + "  column c enum(" + ",".join(
                    f"{j:04d}" + "x" * 56
                    for j in range(670)) + ")\nend\n"),
            # reviewer seq1017 TEXT byte cap: raw pick cap is bytes
            "text pick 16385 bytes": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n"
                "  column c text pick=" + "x" * 16385 + "\nend\n"),
            "text pick 4097 four-byte chars": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n"
                "  column c text pick=" + "\U0001F600" * 4097
                + "\nend\n"),
            "unique text": """\
database d
table t rows=10
  column id bigint pk
  column c text unique template=u{row}
end
""",
            "unique varchar(769)": """\
database d
table t rows=10
  column id bigint pk
  column c varchar(769) unique template=u{row}
end
""",
            "uppercase identifier (case-variant duplicate)": """\
database d
table t rows=10
  column Id bigint pk
end
""",
            "nullable pk": """\
database d
table t rows=10
  column id bigint pk nullable=5
end
""",
            "empty parent, nonempty fk child": """\
database d
table parent rows=0
  column id bigint pk
end
table child rows=10
  column id bigint pk
  column parent_id bigint fk=parent.id
end
""",
            "weights mismatch": """\
database d
table t rows=10
  column id bigint pk
  column c enum(x,y) weights=1
end
""",
            # InnoDB-reserved column names (CREATE error 1166)
            **{f"reserved column {name}": (
                "database d\ntable t rows=1\n"
                f"  column {name} bigint range=0..5\nend\n")
               for name in ("db_row_id", "db_trx_id",
                            "db_roll_ptr", "fts_doc_id")},
            # server-owned database names
            **{f"reserved database {name}": (
                f"database {name}\ntable t rows=1\n"
                "  column id bigint pk\nend\n")
               for name in ("mysql", "sys", "information_schema",
                            "performance_schema")},
            # multi-byte template typo: exit 2, never a trap
            "template x{row\u00e9}": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n"
                "  column c varchar(50) template=x{row\u00e9}\n"
                "end\n"),
            "template {ro\u20ac}": (
                "database d\ntable t rows=1\n"
                "  column id bigint pk\n"
                "  column c varchar(50) template={ro\u20ac}\n"
                "end\n"),
        }
        for label, text in refusal_cases.items():
            out = td / "refused.sql"
            if out.exists():
                out.unlink()
            r = forge(text, 42, out, td, name="refuse.forge")
            check(r.returncode == 2 and not out.exists()
                  and r.stdout == "" and "error:" in r.stderr,
                  f"refusal: {label}", r.stderr.strip())
        no_temps("schema refusals")

        # ---- escaping round-trip + nullable=100 empty parent ----
        esc = """\
database d
table parent rows=0
  column id bigint pk
end
table child rows=50
  column id bigint pk
  column parent_id bigint nullable=100 fk=parent.id
  column label varchar(30) pick=o'brien|back\\slash|plain
end
"""
        out = td / "esc.sql"
        r = forge(esc, 3, out, td, name="esc.forge")
        check(r.returncode == 0, "nullable=100 fk to empty parent ok",
              r.stderr.strip())
        if r.returncode == 0:
            rows = parse_inserts(out.read_text())["child"][1]
            check(all(row[1] is None for row in rows),
                  "nullable=100 yields all NULL")
            check({row[2] for row in rows}
                  <= {"o'brien", "back\\slash", "plain"}
                  and len({row[2] for row in rows}) == 3,
                  "quote/backslash pick values round-trip",
                  str(sorted({row[2] for row in rows})))
            m = re.search(r"bytes=(\d+)", r.stdout)
            check(m and int(m.group(1)) == out.stat().st_size,
                  "receipt bytes == file size")

        # ---- planted temp symlink is not followed ----
        victim = td / "victim.txt"
        victim.write_text("VICTIM\n")
        planted = td / "planted.sql.forge-tmp"
        planted.symlink_to(victim)
        out = td / "planted.sql"
        r = forge(SHOP_LIKE, 42, out, td, name="planted.forge")
        check(r.returncode == 0 and victim.read_text() == "VICTIM\n"
              and planted.is_symlink(),
              "planted temp symlink not followed, next name used",
              r.stderr.strip())
        planted.unlink()
        no_temps("planted-symlink run")

        # ---- byte-capped INSERT chunks with wide rows ----
        wide = "database d\ntable t rows=1000\n" \
            "  column id bigint pk\n" \
            "  column body text template=" + "x" * 4000 + "{row}\nend\n"
        out = td / "wide.sql"
        r = forge(wide, 3, out, td, name="wide.forge")
        check(r.returncode == 0, "wide-row run ok", r.stderr.strip())
        if r.returncode == 0:
            stmts = re.findall(r"INSERT INTO.*?;\n", out.read_text(),
                               re.S)
            check(len(stmts) > 2
                  and all(len(s.encode()) <= 1048576 + 2
                          for s in stmts),
                  "INSERT chunks byte-capped at ~1MiB",
                  f"{len(stmts)} statements, max "
                  f"{max(len(s.encode()) for s in stmts)} bytes")
            rows = parse_inserts(out.read_text())["t"][1]
            check(len(rows) == 1000, "wide-row count intact")

        # ---- server-semantics accept shapes ----
        collide = """\
database d
table p rows=10
  column id bigint pk
end
table a_b rows=10
  column id bigint pk
  column c bigint fk=p.id
  column r int range=1..9
end
table a rows=10
  column id bigint pk
  column b_c bigint fk=p.id
  column r int range=1..9
end
"""
        out = td / "collide.sql"
        r = forge(collide, 1, out, td, name="collide.forge")
        names = re.findall(r"CONSTRAINT `(\w+)`",
                           out.read_text()) if r.returncode == 0 else []
        check(r.returncode == 0 and len(names) == len(set(names)) == 4,
              "a_b.c / a.b_c constraint names numbered, no collision",
              str(names))
        long40 = "x" * 40
        long_schema = (f"database d\ntable p rows=10\n"
                       f"  column id bigint pk\nend\n"
                       f"table {long40} rows=10\n"
                       f"  column id bigint pk\n"
                       f"  column {long40} bigint fk=p.id\nend\n")
        out = td / "long.sql"
        r = forge(long_schema, 1, out, td, name="long.forge")
        check(r.returncode == 0 and "CONSTRAINT `fk_1`" in
              out.read_text(),
              "40-char table+column fk name numbered, under 64",
              r.stderr.strip())
        exact = """\
database d
table t rows=400
  column id bigint pk
  column c enum(Apple,apple,cafe,café)
  column label varchar(40) pick=o'brien|back\\slash|café|naïve
end
"""
        out = td / "exact.sql"
        r = forge(exact, 11, out, td, name="exact.forge")
        rows = parse_inserts(out.read_text())["t"][1] \
            if r.returncode == 0 else []
        check({row[1] for row in rows}
              == {"Apple", "apple", "cafe", "café"}
              and {row[2] for row in rows}
              == {"o'brien", "back\\slash", "café", "naïve"},
              "enum case/accent + quote/unicode values exact",
              str(sorted({row[1] for row in rows})))
        bounds = """\
database d
table t rows=2000
  column id int pk seq=-2147483648
  column a int range=-2147483648..2147483647
  column d decimal(18,2) range=-9999999999999999.99..9999999999999999.99
end
"""
        out = td / "bounds.sql"
        r = forge(bounds, 11, out, td, name="bounds.forge")
        rows = parse_inserts(out.read_text())["t"][1] \
            if r.returncode == 0 else []
        check(r.returncode == 0
              and int(rows[0][0]) == -2147483648
              and all(-2147483648 <= int(row[1]) <= 2147483647
                      for row in rows)
              and all(abs(Decimal(row[2]))
                      <= Decimal("9999999999999999.99")
                      for row in rows),
              "signed int / decimal(18,2) boundary values in range",
              r.stderr.strip())
        streams = """\
database d
table ab rows=200
  column id bigint pk
  column c int range=0..1000000000
end
table a rows=200
  column id bigint pk
  column bc int range=0..1000000000
end
"""
        out = td / "streams.sql"
        r = forge(streams, 42, out, td, name="streams.forge")
        tabs = parse_inserts(out.read_text()) if r.returncode == 0 else {}
        seq_ab = [row[1] for row in tabs["ab"][1]]
        seq_a = [row[1] for row in tabs["a"][1]]
        check(seq_ab != seq_a,
              "ab.c and a.bc column streams differ (separator)")
        prefix_rows = []
        for n in (1000, 2000):
            schema = (f"database d\ntable t rows={n}\n"
                      "  column id bigint pk\n"
                      "  column v int range=0..1000000000\n"
                      "  column kind enum(a,b,c) weights=5,3,2\nend\n")
            out = td / f"prefix{n}.sql"
            r = forge(schema, 42, out, td, name=f"prefix{n}.forge")
            assert r.returncode == 0, r.stderr
            prefix_rows.append(parse_inserts(out.read_text())["t"][1])
        check(prefix_rows[0] == prefix_rows[1][:1000],
              "rows=1000 is a prefix of rows=2000 (no fk range moved)")

        # ---- v3/v4 row-size / key / enum accept edges ----
        def wide_schema(cols, parent=False):
            head = ("database d\ntable p rows=10\n"
                    "  column id bigint pk\nend\n"
                    if parent else "database d\n")
            return (head + "table t rows=1\n"
                    "  column id bigint pk\n" + cols + "end\n")

        accept_cases = {
            # Reviewer gate edge, under side: 26+190*41+38*8=8120
            "190 text + 38 bigint (inline sum 8120)": wide_schema(
                "".join(f"  column t{i} text pick=x\n"
                        for i in range(190))
                + "".join(f"  column b{i} bigint range=0..9\n"
                          for i in range(38))),
            "197 varchar(64) columns (inline sum 8103)":
                wide_schema("".join(
                    f"  column c{i} varchar(64) pick=x\n"
                    for i in range(197))),
            "15x varchar(1024) declared width": wide_schema(
                "".join(f"  column c{i} varchar(1024) pick=x\n"
                        for i in range(15))),
            "64x varchar(255) declared width": wide_schema(
                "".join(f"  column c{i} varchar(255) pick=x\n"
                        for i in range(64))),
            "63 fk columns + pk (64 keys)": wide_schema(
                "".join(f"  column f{i} bigint fk=p.id\n"
                        for i in range(63)), parent=True),
            "63 unique columns + pk (64 keys)": wide_schema(
                "".join(f"  column u{i} bigint unique seq\n"
                        for i in range(63))),
            "enum 1024 labels of 60 chars": wide_schema(
                "  column c enum(" + ",".join(
                    f"{i:04d}" + "x" * 56
                    for i in range(1024)) + ")\n"),
            "enum label 255 characters": wide_schema(
                "  column c enum(" + "x" * 255 + ",y)\n"),
            # v4 edges (reviewer seq1021/reviewer seq1017)
            "190 text + 61 decimal(10,0) (inline sum 8121)":
                wide_schema(
                    "".join(f"  column t{i} text pick=x\n"
                            for i in range(190))
                    + "".join(
                        f"  column d{i} decimal(10,0) range=0..9\n"
                        for i in range(61))),
            "enum 1000 labels of 64 chars": wide_schema(
                "  column c enum(" + ",".join(
                    f"{j:04d}" + "x" * 60
                    for j in range(1000)) + ")\n"),
            "255 enum columns": (
                "database d\ntable t rows=1\n" + "".join(
                    f"  column c{i} enum(a{i},b{i})\n"
                    for i in range(255)) + "end\n"),
            # same checks as the refusal, enum 660x60 = 64909
            "100 long-name checks + enum 660x60 definition":
                wide_schema(
                    "".join(
                        "  column " + f"c{i}"
                        + "x" * (64 - len(f"c{i}"))
                        + " bigint range=0..1000000\n"
                        for i in range(100))
                    + "  column c enum(" + ",".join(
                        f"{j:04d}" + "x" * 56
                        for j in range(660)) + ")\n"),
            "text pick 16384 bytes": wide_schema(
                "  column c text pick=" + "x" * 16384 + "\n"),
            "text pick 4096 four-byte chars (16384 bytes)":
                wide_schema(
                    "  column c text pick=" + "\U0001F600" * 4096
                    + "\n"),
            # near-miss reserved names are ordinary identifiers
            "column db_row_id2": wide_schema(
                "  column db_row_id2 bigint range=0..5\n"),
            "database mysql2": (
                "database mysql2\ntable t rows=1\n"
                "  column id bigint pk\nend\n"),
        }
        for label, text in accept_cases.items():
            out = td / "accepted.sql"
            if out.exists():
                out.unlink()
            r = forge(text, 42, out, td, name="accept.forge")
            check(r.returncode == 0 and out.exists(),
                  f"accept: {label}", r.stderr.strip())
        no_temps("v5 accept edges")

        # reviewer seq1017: widest template the 16384-byte raw cap
        # allows (3276 x {row}); final row renders 6552 bytes,
        # far under the 65535 TEXT per-value limit. At the
        # 100M-row cap the same template renders 29484 bytes.
        out = td / "maxholes.sql"
        r = forge("database d\ntable t rows=10\n"
                  "  column id bigint pk\n"
                  "  column c text template=" + "{row}" * 3276
                  + "\nend\n", 42, out, td, name="maxholes.forge")
        ok = r.returncode == 0
        if ok:
            rows = parse_inserts(out.read_text())["t"][1]
            ok = (len(rows) == 10
                  and len(rows[-1][1].encode()) == 6552
                  and len(rows[0][1].encode()) == 3276)
        check(ok, "max {row} expansion renders under TEXT limit",
              r.stderr.strip())

        # ---- large run: 1M rows, time + peak RSS ----
        big = """\
database gate_db
table parent rows=10000
  column id bigint pk
  column email varchar(80) unique template=user{row}@example.test
end
table child rows=990000
  column id bigint pk
  column parent_id bigint fk=parent.id dist=skew
  column amount decimal(12,2) range=0.01..9999.99
  column kind enum(a,b,c,d) weights=40,30,20,10
  column note varchar(60) nullable=10 template=note-{row}
end
"""
        big_schema = td / "big.forge"
        big_schema.write_text(big)
        big_out = td / "big.sql"
        wrapper = (
            "import resource,subprocess,sys;"
            "r=subprocess.run(sys.argv[1:]);"
            "print(resource.getrusage(resource.RUSAGE_CHILDREN)"
            ".ru_maxrss);"
            "sys.exit(r.returncode)")
        start = time.monotonic()
        r = run([sys.executable, "-c", wrapper, str(FORGE),
                 "--schema", str(big_schema), "--seed", "5",
                 "--out", str(big_out)], cwd=td)
        elapsed = time.monotonic() - start
        lines = r.stdout.strip().splitlines()
        rss_kib = int(lines[-1]) if lines else -1
        check(r.returncode == 0 and "rows=1000000" in r.stdout,
              "1M-row run completes", lines[0] if lines else r.stderr)
        check(0 < rss_kib < 50 * 1024,
              "1M-row peak RSS under 50MiB",
              f"{rss_kib / 1024:.1f}MiB in {elapsed:.2f}s")
        big_sql = big_out.read_text()
        counts = Counter()
        for m in re.finditer(r"INSERT INTO `([a-z0-9_]+)`", big_sql):
            counts[m.group(1)] += 1
        check(counts["parent"] == 20 and counts["child"] == 1980,
              "1M-row INSERT chunk counts (500 rows each)",
              str(dict(counts)))
        no_temps("1M-row run")

        # ---- 10M narrow rows: memory stays flat ----
        huge_schema = td / "huge.forge"
        huge_schema.write_text(
            "database gate_db\ntable t rows=10000000\n"
            "  column id bigint pk\n"
            "  column v int range=0..1000000\nend\n")
        huge_out = td / "huge.sql"
        start = time.monotonic()
        r = run([sys.executable, "-c", wrapper, str(FORGE),
                 "--schema", str(huge_schema), "--seed", "5",
                 "--out", str(huge_out)], cwd=td)
        elapsed = time.monotonic() - start
        lines = r.stdout.strip().splitlines()
        rss_kib = int(lines[-1]) if lines else -1
        check(r.returncode == 0 and "rows=10000000" in r.stdout,
              "10M-row run completes", lines[0] if lines else r.stderr)
        check(0 < rss_kib < 50 * 1024,
              "10M-row peak RSS under 50MiB (flat vs 1M)",
              f"{rss_kib / 1024:.1f}MiB in {elapsed:.2f}s, "
              f"{huge_out.stat().st_size} bytes out")
        no_temps("10M-row run")

    server = next((b for b in ("mariadbd", "mysqld", "mariadb",
                               "mysql") if shutil.which(b)), None)
    if server:
        print(f"NOTE strict server import not run by this gate "
              f"({server} exists locally; verified externally "
              f"on real MySQL/MariaDB servers)")
    else:
        print("NOTE strict server import not run by this gate: "
              "no local MySQL/MariaDB binary (verified "
              "externally on real servers)")

    print(f"gate: {CHECKS - len(FAILURES)}/{CHECKS} checks passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
