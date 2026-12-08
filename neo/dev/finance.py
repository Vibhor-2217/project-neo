"""Reading your own bank or card statement (a CSV) and saying where the money went. Read-only analysis: nothing here can connect to a
bank, a broker or a payment service, buy, sell or move money, and it gives no investment advice."""

import re
from pathlib import Path

import pandas as pd

from neo.dev.data import DataError, load_table

CATEGORIES = {
    "food": ("restaurant", "cafe", "coffee", "pizza", "swiggy", "zomato", "mcdonald", "starbucks", "grocery", "supermarket", "bigbasket", "food", "bakery", "dominos"),
    "transport": ("uber", "ola", "fuel", "petrol", "diesel", "metro", "taxi", "railway", "irctc", "parking", "toll", "bus", "flight", "airlines"),
    "shopping": ("amazon", "flipkart", "myntra", "store", "mall", "shop", "ikea", "walmart"),
    "bills": ("electric", "water", "gas", "internet", "broadband", "phone", "mobile", "recharge", "insurance", "rent", "airtel", "jio", "vodafone"),
    "entertainment": ("netflix", "spotify", "prime", "cinema", "movie", "game", "steam", "youtube", "hotstar"),
    "health": ("pharmacy", "hospital", "clinic", "doctor", "medical", "apollo", "gym", "dental"),
    "income": ("salary", "payroll", "refund", "interest", "dividend", "deposit"),
    "transfers": ("transfer", "upi", "neft", "imps", "atm", "withdrawal"),
}
_DATE = ("date", "posted", "transaction date", "txn date", "value date")
_TEXT = ("description", "details", "narration", "memo", "merchant", "payee", "particulars", "name")
_AMOUNT = ("amount", "value", "amt")
_DEBIT = ("debit", "withdrawal", "paid out", "dr")
_CREDIT = ("credit", "deposit", "paid in", "cr")


def _column(frame: pd.DataFrame, names: tuple) -> str | None:
    lowered = {c.lower(): c for c in frame.columns}
    for name in names:
        if name in lowered:
            return lowered[name]
    return next((c for low, c in lowered.items() if any(re.search(rf"\b{re.escape(n)}\b", low) for n in names)), None)


def read_transactions(path: Path) -> pd.DataFrame:
    """A table with date, description and amount (negative = money out)."""
    frame = load_table(path)
    date, text = _column(frame, _DATE), _column(frame, _TEXT)
    amount, debit, credit = _column(frame, _AMOUNT), _column(frame, _DEBIT), _column(frame, _CREDIT)
    if date is None or (amount is None and debit is None and credit is None):
        raise DataError("I need a statement with a date column and an amount (or debit and credit) column. The columns here are: " + ", ".join(frame.columns[:10]))

    def number(series):
        return pd.to_numeric(series.astype(str).str.replace(r"[^\d.\-()]", "", regex=True).str.replace(r"^\((.*)\)$", r"-\1", regex=True), errors="coerce")

    if amount is not None:
        value = number(frame[amount])
    else:
        value = number(frame[credit]).fillna(0) if credit else 0
        if debit:
            value = value - number(frame[debit]).fillna(0).abs()
    raw_dates = frame[date].astype("string").str.strip()
    iso = raw_dates.str.match(r"^\d{4}-\d{2}-\d{2}(?:$|[ T])", na=False)
    dates = pd.to_datetime(raw_dates.where(~iso), format="mixed", dayfirst=True, errors="coerce")
    if iso.any():
        # Keep the bank's local posting day; converting a midnight timestamp to UTC can change its month.
        local = raw_dates[iso].str.replace(r"(?<=\d)(?:Z|[+-]\d\d:?\d\d)$", "", regex=True)
        dates.loc[iso] = pd.to_datetime(local, format="ISO8601", errors="coerce")
    out = pd.DataFrame({"date": dates, "description": frame[text].astype(str) if text else "", "amount": value})
    out = out.dropna(subset=["date", "amount"])
    if out.empty:
        raise DataError("I couldn't find any rows with a date and an amount")
    out["category"] = out["description"].map(categorise)
    return out.reset_index(drop=True)


def categorise(description: str) -> str:
    low = str(description).lower()
    for name, words in CATEGORIES.items():
        if any(w in low for w in words):
            return name
    return "other"


def money(value: float) -> str:
    return f"{abs(value):,.2f}"


def summary(tx: pd.DataFrame) -> str:
    income, spent = tx.loc[tx.amount > 0, "amount"].sum(), -tx.loc[tx.amount < 0, "amount"].sum()
    first, last = tx.date.min(), tx.date.max()
    lines = [f"{len(tx)} transactions from {first:%d %b %Y} to {last:%d %b %Y}", f"Money in: {money(income)}   Money out: {money(spent)}   Net: {'+' if income >= spent else '-'}{money(income - spent)}"]
    big = tx[tx.amount < 0].nsmallest(3, "amount")
    if len(big):
        lines.append("Biggest expenses: " + "; ".join(f"{r.description[:28]} {money(r.amount)} ({r.date:%d %b})" for r in big.itertuples()))
    odd = _unusual(tx)
    if odd:
        lines.append("Unusually large: " + "; ".join(f"{d[:24]} {money(a)}" for d, a in odd[:3]))
    recurring = _recurring(tx)
    if recurring:
        lines.append("Looks recurring: " + ", ".join(recurring[:5]))
    lines.append("This describes your own statement. It is not financial advice.")
    return "\n".join(lines)


def _unusual(tx: pd.DataFrame) -> list[tuple[str, float]]:
    out = tx[tx.amount < 0]
    if len(out) < 8:
        return []
    cutoff = out.amount.mean() - 3 * out.amount.std()
    return [(r.description, r.amount) for r in out[out.amount < cutoff].itertuples()]


def _recurring(tx: pd.DataFrame) -> list[str]:
    out = tx[tx.amount < 0].assign(month=lambda d: d.date.dt.to_period("M"), key=lambda d: d.description.str.lower().str.replace(r"[\d#*]+", "", regex=True).str.strip().str[:20])
    counts = out.groupby("key").month.nunique()
    return [k for k, n in counts.items() if n >= 3 and k]


def by_category(tx: pd.DataFrame) -> str:
    spent = tx[tx.amount < 0].groupby("category").amount.sum().abs().sort_values(ascending=False)
    if spent.empty:
        return "There is no spending in this statement."
    total = spent.sum()
    return "\n".join(f"{name}: {money(value)} ({value / total * 100:.0f}%)" for name, value in spent.items()) + f"\nTotal spent: {money(total)}"


def trend(tx: pd.DataFrame) -> str:
    monthly = tx.assign(month=tx.date.dt.to_period("M")).groupby("month").amount.agg(lambda s: -s[s < 0].sum()).sort_index()
    if monthly.empty:
        return "There is no spending in this statement."
    lines = [f"{m}: {money(v)}" for m, v in monthly.items()]
    if len(monthly) >= 2 and monthly.iloc[-2]:
        change = (monthly.iloc[-1] - monthly.iloc[-2]) / monthly.iloc[-2] * 100
        lines.append(f"The latest month is {abs(change):.0f}% {'higher' if change > 0 else 'lower'} than the month before.")
    return "\n".join(lines)
