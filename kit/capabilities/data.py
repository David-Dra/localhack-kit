"""data: ask questions about a spreadsheet. The model writes one SELECT; a read-only SQLite guard runs it.

A dropped CSV becomes a table in an in-memory SQLite database for its (app, session). The model sees the schema and a
few sample rows and replies {"sql": "..."}. The SQL runs inside AMD GAIA's `readonly()` window: an SQLite authorizer
that allows only reads, so INSERT, UPDATE, DELETE, DROP, ATTACH and pragmas are refused by SQLite itself, not by
matching the text (a model talked into "DROP TABLE" by a cell can't do it). A row cap and a time limit stop runaway
queries. Without GAIA the kit's own authorizer does the same. A second call turns the rows into a short answer.

shortcut: in-memory, lost on restart, like docs; persist to runs/ if the team needs it.
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import PurePath

from kit import injection, llm
from kit.apps import AppSpec, RunRequest
from kit.config import Config
from kit.prompts import render

TYPES = (".csv", ".tsv")
MAX_BYTES = 20 * 1024 * 1024
MAX_ROWS_IN = 200_000
MAX_TABLES = 8
MAX_ROWS_OUT = 200  # rows sent to the page
ANSWER_ROWS = 30  # rows the answer step reads
SAMPLE_ROWS = 3  # rows the SQL step sees per table
TIME_LIMIT_S = 5.0
SCAN_VALUES = 5000  # distinct text values per column checked for prompt injection
# Words the model would have to quote as column names; renamed so plain SQL keeps working.
RESERVED = set(
    "select from where group order by table index limit join values case when end default check primary key "
    "references union on in is not and or as".split()
)


@dataclass
class Table:
    name: str
    file: str
    columns: list[tuple[str, str]]  # (name, INTEGER | REAL | TEXT)
    rows: int
    flagged: list[str] = field(default_factory=list)  # why some cells look like instructions to an AI

    def public(self) -> dict:
        return {**asdict(self), "columns": [{"name": n, "type": t} for n, t in self.columns]}


class Dataset:
    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.tables: dict[str, Table] = {}
        self.lock = threading.Lock()


STORE: dict[tuple[str, str], Dataset] = {}
_store_lock = threading.Lock()


def _dataset(app: AppSpec, session: str, create: bool = False) -> Dataset | None:
    with _store_lock:
        ds = STORE.get((app.name, session))
        if ds is None and create:
            ds = STORE[(app.name, session)] = Dataset()
        return ds


def identifier(name: str, taken: set[str] | None = None) -> str:
    """A plain SQL name: lower case letters, digits and _, not starting with a digit, not a keyword, unique."""
    base = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_") or "col"
    if base[0].isdigit():
        base = f"c_{base}"
    if base in RESERVED:
        base = f"{base}_"
    out, n = base, 2
    while taken is not None and out in taken:
        out, n = f"{base}_{n}", n + 1
    return out


_INT = re.compile(r"-?\d{1,18}")
_REAL = re.compile(r"-?(\d+\.\d*|\.\d+|\d+)([eE][-+]?\d+)?")


def _column_type(values: list[str]) -> str:
    present = [v for v in values if v != ""]
    if present and all(_INT.fullmatch(v) for v in present):
        return "INTEGER"
    if present and all(_REAL.fullmatch(v) for v in present):
        return "REAL"
    return "TEXT"


def _convert(value: str, kind: str):
    if value == "":
        return None
    return int(value) if kind == "INTEGER" else float(value) if kind == "REAL" else value


def _rows(data: bytes, filename: str) -> list[list[str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    sample = text[:20_000]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if filename.lower().endswith(".tsv") else csv.excel
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) < 2:
        raise ValueError(f"{filename}: needs a header row and at least one data row")
    if len(rows) - 1 > MAX_ROWS_IN:
        raise ValueError(f"{filename}: {len(rows) - 1} rows; the limit is {MAX_ROWS_IN}")
    return rows


def add_table(app: AppSpec, session: str, filename: str, data: bytes) -> dict:
    """Load a CSV/TSV as a table for this session; returns its public description."""
    if PurePath(filename).suffix.lower() not in TYPES:
        raise ValueError(f"{filename}: only {', '.join(TYPES)} files")
    if len(data) > MAX_BYTES:
        raise ValueError(f"{filename}: larger than {MAX_BYTES // (1024 * 1024)} MB")
    header, *body = _rows(data, filename)
    width = len(header)
    body = [(r + [""] * width)[:width] for r in body]
    taken: set[str] = set()
    names = []
    for h in header:
        names.append(identifier(h, taken))
        taken.add(names[-1])
    kinds = [_column_type([r[i] for r in body]) for i in range(width)]
    ds = _dataset(app, session, create=True)
    assert ds is not None
    with ds.lock:
        name = identifier(PurePath(filename).stem)  # the same file again replaces its table
        if name not in ds.tables and len(ds.tables) >= MAX_TABLES:
            raise ValueError(f"{filename}: this session already has {MAX_TABLES} tables; clear them first")
        cols = ", ".join(f'"{n}" {k}' for n, k in zip(names, kinds, strict=True))
        ds.conn.execute(f'DROP TABLE IF EXISTS "{name}"')
        ds.conn.execute(f'CREATE TABLE "{name}" ({cols})')
        marks = ", ".join("?" * width)
        ds.conn.executemany(
            f'INSERT INTO "{name}" VALUES ({marks})',
            ([_convert(v, k) for v, k in zip(r, kinds, strict=True)] for r in body),
        )
        ds.conn.commit()
        flagged = []
        for i, kind in enumerate(kinds):
            if kind != "TEXT":
                continue
            # One cell at a time: the patterns span line breaks, so joined cells could match across rows.
            for value in list(dict.fromkeys(r[i] for r in body if r[i]))[:SCAN_VALUES]:
                flagged += [f"column {names[i]}: {hit['why']}" for hit in injection.scan(value)]
        table = Table(name, filename, list(zip(names, kinds, strict=True)), len(body), sorted(set(flagged)))
        ds.tables[name] = table
    return table.public()


def tables(app: AppSpec, session: str) -> list[dict]:
    ds = _dataset(app, session)
    return [t.public() for t in ds.tables.values()] if ds else []


def clear(app: AppSpec, session: str) -> int:
    with _store_lock:
        ds = STORE.pop((app.name, session), None)
    if not ds:
        return 0
    with ds.lock:
        ds.conn.close()
    return len(ds.tables)


def samples(app: AppSpec) -> list[str]:
    folder = app.dir / "samples"
    return sorted(p.name for p in folder.glob("*") if p.suffix.lower() in TYPES) if folder.is_dir() else []


def add_sample(app: AppSpec, session: str, name: str) -> dict:
    if name not in samples(app):
        raise ValueError(f"no sample '{name}' in apps/{app.name}/samples/")
    return add_table(app, session, name, (app.dir / "samples" / name).read_bytes())


# ---------- the read-only guard ----------
@contextmanager
def _kit_readonly(conn: sqlite3.Connection) -> Iterator[list[str]]:
    """The kit's own read-only window, used when GAIA is not installed: the same rule as GAIA's."""
    denied: list[str] = []

    def authorizer(action, arg1, _arg2, _db, _trigger):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        denied.append(f"action={action} arg={arg1!r}")
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorizer)
    try:
        yield denied
    finally:
        conn.set_authorizer(None)


def guard() -> tuple[Callable, str]:
    """(readonly context manager, engine name): AMD GAIA's when installed, else the kit's."""
    try:
        from gaia.database.sql_safety import readonly
    except ImportError:
        return _kit_readonly, "kit"
    return readonly, "gaia"


class Refused(Exception):
    """The query tried to write, change the schema or attach a file."""


def query(ds: Dataset, sql: str) -> tuple[list[str], list[dict], bool]:
    """(columns, rows up to MAX_ROWS_OUT, truncated) for one read-only statement. Raises Refused or sqlite3.Error."""
    readonly, _ = guard()
    deadline = time.monotonic() + TIME_LIMIT_S
    with ds.lock:
        ds.conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        try:
            with readonly(ds.conn) as denied:
                mark = len(denied)
                try:
                    cur = ds.conn.execute(sql)
                    fetched = cur.fetchmany(MAX_ROWS_OUT + 1)
                except sqlite3.DatabaseError as e:
                    if len(denied) > mark:
                        raise Refused(str(e)) from e
                    if "interrupted" in str(e):
                        raise sqlite3.OperationalError(f"the query ran longer than {TIME_LIMIT_S:g} s") from e
                    raise
        finally:
            ds.conn.set_progress_handler(None, 0)
    columns = [d[0] for d in cur.description or []]
    rows = [dict(zip(columns, tuple(r), strict=True)) for r in fetched[:MAX_ROWS_OUT]]
    return columns, rows, len(fetched) > MAX_ROWS_OUT


# ---------- the model's part ----------
_SQL_FENCE = re.compile(r"```(?:sql|SQL)?\s*(.*?)```", re.DOTALL)
_SQL_START = re.compile(r"\b(SELECT|WITH|INSERT|UPDATE|DELETE|DROP|CREATE|ALTER|ATTACH|PRAGMA|REPLACE)\b", re.I)


def sql_from(text: str) -> str:
    """The SQL in a model reply: {"sql": ...}, a ```sql fence, or the text from the first SQL keyword on."""
    parsed = llm.parse_json(text)
    if isinstance(parsed.get("sql"), str) and parsed["sql"].strip():
        return parsed["sql"].strip().rstrip(";").strip()
    fence = _SQL_FENCE.search(text)
    candidate = fence.group(1) if fence else text
    m = _SQL_START.search(candidate)
    if not m:
        raise ValueError("the model did not write SQL; ask again, naming a column")
    return candidate[m.start() :].strip().rstrip(";").strip()


def schema(ds: Dataset) -> str:
    parts = []
    for t in ds.tables.values():
        cols = ", ".join(f"{n} {k}" for n, k in t.columns)
        sample = ds.conn.execute(f'SELECT * FROM "{t.name}" LIMIT {SAMPLE_ROWS}').fetchall()
        lines = [" | ".join("" if v is None else str(v) for v in tuple(r)) for r in sample]
        parts.append(f"TABLE {t.name} ({cols})  -- {t.rows} rows\nsample rows:\n" + "\n".join(lines))
    return "\n\n".join(parts)


def _as_text(columns: list[str], rows: list[dict]) -> str:
    out = [" | ".join(columns)]
    out += [" | ".join("" if r[c] is None else str(r[c]) for c in columns) for r in rows[:ANSWER_ROWS]]
    return "\n".join(out)


_TIME = re.compile(
    r"^\d{4}(-\d{2}(-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?)?)?$|^\d{4}-W\d{2}$|^\d{4}-Q[1-4]$"
    r"|^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*( \d{4})?$",
    re.IGNORECASE,
)


def chart(columns: list[str], rows: list[dict]) -> dict | None:
    """A label and a number: a line chart when the labels are times (2026, 2026-03, 2026-03-14, 2026-Q1, March…)
    for 3 to 400 rows, else a bar chart for 2 to 40 rows."""
    if len(columns) != 2 or len(rows) < 2:
        return None
    x, y = columns
    if not all(isinstance(r[y], int | float) or r[y] is None for r in rows):
        return None
    if 3 <= len(rows) <= 400 and all(r[x] is not None and _TIME.match(str(r[x]).strip()) for r in rows):
        return {"type": "line", "x": x, "y": y}
    return {"type": "bar", "x": x, "y": y} if len(rows) <= 40 else None


def run(cfg: Config, app: AppSpec, req: RunRequest) -> llm.Result:
    ds = _dataset(app, req.session)
    if not ds or not ds.tables:
        raise ValueError("Add a table first: drop a .csv file into the box above, or try the sample.")
    question = req.input.strip()
    if not question:
        raise ValueError("Ask a question about the table, e.g. 'total amount per category'.")
    t0 = time.perf_counter()
    _, engine = guard()
    system = render(app.dir, req.prompt, schema=schema(ds), input=question)
    messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    first = llm.chat(cfg, messages, role="chat", model=req.model, temperature=0)
    tokens = first.tokens or 0
    sql, fixed = sql_from(first.text), False
    data: dict = {"engine": engine, "tables": list(ds.tables)}
    try:
        try:
            columns, rows, truncated = query(ds, sql)
        except sqlite3.Error as e:
            # One repair round: the model sees SQLite's error and writes the query again.
            retry = messages + [
                {"role": "assistant", "content": first.text},
                {"role": "user", "content": render(app.dir, "_fix", error=str(e), sql=sql)},
            ]
            second = llm.chat(cfg, retry, role="chat", model=req.model, temperature=0)
            tokens += second.tokens or 0
            sql, fixed = sql_from(second.text), True
            columns, rows, truncated = query(ds, sql)
    except Refused as e:
        return llm.Result(
            text="🛡 Refused: that query tries to change the data. Data Desk only reads your tables.",
            ms=int((time.perf_counter() - t0) * 1000),
            model=first.model,
            tokens=tokens or None,
            data={**data, "sql": sql, "blocked": str(e), "fixed": fixed},
            device=first.device,
            backend=first.backend,
            route=first.route,
        )
    except sqlite3.Error as e:
        raise ValueError(f"The query failed twice ({e}). Rephrase the question or name the columns. SQL: {sql}") from e
    answer_prompt = render(
        app.dir, "_answer", input=question, sql=sql, rows=_as_text(columns, rows), row_count=len(rows)
    )
    answer = llm.chat(cfg, [{"role": "user", "content": answer_prompt}], role="chat", model=req.model)
    answer.tokens = (answer.tokens or 0) + tokens or None
    answer.ms = int((time.perf_counter() - t0) * 1000)
    answer.data = {
        **data,
        "sql": sql,
        "fixed": fixed,
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "truncated": truncated,
        "chart": chart(columns, rows),
    }
    return answer
