"""Data work, read-only: look at a table, ask it questions in SQL (SELECT only), and fit a quick baseline model inside a time budget.

Nothing here writes to your data files. A database is opened read-only; a spreadsheet or CSV is loaded into memory.
"""

import re
import sqlite3
import time
from pathlib import Path

import pandas as pd

MAX_BYTES = 60 * 1024 * 1024
MAX_ROWS = 1_000_000
TABLE_SUFFIXES = {".csv", ".tsv", ".txt", ".xlsx", ".xls", ".json"}
DB_SUFFIXES = {".db", ".sqlite", ".sqlite3"}


class DataError(Exception):
    """A readable reason a data step could not be done."""


def load_table(path: Path) -> pd.DataFrame:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in TABLE_SUFFIXES:
        raise DataError(f"I can read {', '.join(sorted(TABLE_SUFFIXES))} files, not {suffix or 'that'}")
    try:
        if path.stat().st_size > MAX_BYTES:
            raise DataError("that file is bigger than 60 MB, which is too big to load safely")
        if suffix in (".csv", ".txt"):
            frame = pd.read_csv(path, nrows=MAX_ROWS, sep=None, engine="python", encoding_errors="replace")
        elif suffix == ".tsv":
            frame = pd.read_csv(path, sep="\t", nrows=MAX_ROWS, encoding_errors="replace")
        elif suffix == ".json":
            frame = pd.read_json(path)
        else:
            frame = pd.read_excel(path, nrows=MAX_ROWS)
    except DataError:
        raise
    except (OSError, ValueError, pd.errors.ParserError, ImportError) as exc:
        raise DataError(f"I couldn't read that table ({str(exc)[:100]})") from exc
    if frame.empty:
        raise DataError("the table is empty")
    frame.columns = [str(c).strip() for c in frame.columns]
    return frame


def profile(frame: pd.DataFrame) -> str:
    rows, cols = frame.shape
    lines = [f"{rows:,} rows, {cols} columns, {int(frame.duplicated().sum()):,} duplicate rows"]
    for name in frame.columns[:40]:
        column = frame[name]
        missing = column.isna().mean() * 100
        if pd.api.types.is_numeric_dtype(column):
            q1, q3 = column.quantile(0.25), column.quantile(0.75)
            spread = q3 - q1
            outliers = int(((column < q1 - 1.5 * spread) | (column > q3 + 1.5 * spread)).sum()) if spread else 0
            lines.append(f"{name}: number, min {column.min():g}, median {column.median():g}, max {column.max():g}, mean {column.mean():.4g}; "
                         f"{missing:.0f}% missing; {outliers} outliers")
        else:
            top = column.value_counts().head(3)
            lines.append(f"{name}: text, {column.nunique():,} different values, most common " + ", ".join(f"{str(k)[:20]} ({v})" for k, v in top.items()) + f"; {missing:.0f}% missing")
    if cols > 40:
        lines.append(f"... and {cols - 40} more columns")
    return "\n".join(lines)


def describe(frame: pd.DataFrame) -> str:
    numeric = frame.select_dtypes("number")
    if numeric.empty:
        return "There are no number columns to describe."
    stats = numeric.describe().T[["count", "mean", "std", "min", "50%", "max"]].round(3)
    text = stats.to_string()
    if numeric.shape[1] > 1:
        corr = numeric.corr().abs()
        pairs = [(a, b, corr.loc[a, b]) for i, a in enumerate(corr.columns) for b in corr.columns[i + 1:] if corr.loc[a, b] > 0.7]
        if pairs:
            text += "\n\nStrongly related columns: " + ", ".join(f"{a} and {b} ({c:.2f})" for a, b, c in sorted(pairs, key=lambda p: -p[2])[:5])
    return text


# ---- read-only SQL ----------------------------------------------------------------------------------------------------------------------------

_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}


def _authorizer(action, arg1, arg2, db, source):
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def clean_query(query: str) -> str:
    text = re.sub(r"--[^\n]*|/\*.*?\*/", " ", query or "", flags=re.S).strip().rstrip(";").strip()
    if not text:
        raise DataError("what should I ask the data?")
    if ";" in text or not sqlite3.complete_statement(text + ";"):
        raise DataError("one question at a time: a single SELECT statement")
    if not re.match(r"(?is)^(select|with)\b", text):
        raise DataError("I only run SELECT questions. I never change data")
    return text


def sql_query(path: Path, query: str, limit: int = 40, seconds: float = 10.0) -> tuple[list[str], list[tuple], bool]:
    """(column names, rows, whether more rows existed). A database file is opened read-only; a table file becomes a table called `data`."""
    path = Path(path)
    text = clean_query(query)
    if path.suffix.lower() in DB_SUFFIXES:
        try:
            connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
        except sqlite3.Error as exc:
            raise DataError(f"I couldn't open that database ({exc})") from exc
    else:
        connection = sqlite3.connect(":memory:")
        load_table(path).to_sql("data", connection, index=False)
    try:
        connection.execute("PRAGMA query_only = ON")
        connection.set_authorizer(_authorizer)
        began = time.monotonic()
        connection.set_progress_handler(lambda: 1 if time.monotonic() - began > seconds else 0, 10000)
        cursor = connection.execute(text)
        columns = [d[0] for d in cursor.description or []]
        rows = cursor.fetchmany(limit + 1)
        return columns, rows[:limit], len(rows) > limit
    except sqlite3.Error as exc:
        raise DataError(f"the question failed: {str(exc)[:120]}") from exc
    finally:
        connection.close()


def format_rows(columns: list[str], rows: list[tuple], more: bool) -> str:
    if not rows:
        return "No rows matched."
    lines = [" | ".join(columns)] + [" | ".join("" if v is None else str(v)[:30] for v in row) for row in rows]
    return "\n".join(lines) + ("\n... more rows exist" if more else "")


# ---- a baseline model inside a time budget ----------------------------------------------------------------------------------------------------

def baseline_model(frame: pd.DataFrame, target: str, minutes: float = 0.5) -> str:
    from sklearn.compose import ColumnTransformer
    from sklearn.dummy import DummyClassifier, DummyRegressor
    from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LinearRegression, LogisticRegression
    from sklearn.model_selection import cross_val_score
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import OneHotEncoder, StandardScaler

    wanted = next((c for c in frame.columns if c.lower() == target.strip().lower()), None)
    if wanted is None:
        raise DataError(f"there is no column called {target}. The columns are: " + ", ".join(frame.columns[:15]))
    budget = max(0.1, min(float(minutes), 5.0)) * 60
    began = time.monotonic()
    data = frame.dropna(subset=[wanted]).head(20000)
    if len(data) < 30:
        raise DataError("I need at least 30 rows with a value in that column")
    y = data[wanted]
    X = data.drop(columns=[wanted])
    numeric = X.select_dtypes("number").columns.tolist()
    categorical = [c for c in X.columns if c not in numeric and X[c].nunique() <= 30]
    if not numeric and not categorical:
        raise DataError("there are no usable columns to learn from")
    classify = not pd.api.types.is_numeric_dtype(y) or y.nunique() <= 10
    if classify and y.value_counts().min() < 3:
        raise DataError("some answers appear fewer than 3 times, which is too few to test")
    parts = []
    if numeric:
        parts.append(("num", Pipeline([("fill", SimpleImputer(strategy="median")), ("scale", StandardScaler())]), numeric))
    if categorical:
        parts.append(("cat", Pipeline([("fill", SimpleImputer(strategy="most_frequent")), ("hot", OneHotEncoder(handle_unknown="ignore"))]), categorical))
    prep = ColumnTransformer(parts)
    models = ([("always the most common answer", DummyClassifier(strategy="most_frequent")), ("logistic regression", LogisticRegression(max_iter=300)),
               ("random forest", RandomForestClassifier(n_estimators=60, max_depth=8, random_state=0, n_jobs=1))] if classify else
              [("always the average", DummyRegressor()), ("linear regression", LinearRegression()),
               ("random forest", RandomForestRegressor(n_estimators=60, max_depth=8, random_state=0, n_jobs=1))])
    scoring = "accuracy" if classify else "r2"
    results, skipped = [], []
    for name, model in models:
        if time.monotonic() - began > budget:
            skipped.append(name)
            continue
        try:
            score = float(cross_val_score(Pipeline([("prep", prep), ("model", model)]), X, y, cv=3, scoring=scoring).mean())
        except Exception as exc:
            skipped.append(f"{name} (failed: {str(exc)[:60]})")
            continue
        results.append((name, score))
    lines = [f"Predicting {wanted} ({'a category' if classify else 'a number'}) from {len(X.columns)} columns, {len(data):,} rows, 3-fold test, "
             f"score = {'accuracy' if classify else 'R squared'}:"]
    lines += [f"  {name}: {score:.3f}" for name, score in results]
    base = results[0][1] if results else 0
    best = max(results[1:], key=lambda r: r[1], default=None)
    if best:
        lines.append(f"Best: {best[0]}, {best[1] - base:+.3f} better than the baseline.")
        if best[1] >= 0.99:
            lines.append("Warning: a score this high is suspicious. A column may give away the answer (leakage).")
    lines.append(f"Took {time.monotonic() - began:.1f} seconds of a {budget:.0f} second budget." + (f" Skipped for time or errors: {', '.join(skipped)}." if skipped else ""))
    lines.append("This is a quick baseline, not a finished model.")
    return "\n".join(lines)
