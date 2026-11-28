"""Bounded, local analysis over immutable workspace sources."""

import ast
import csv
import io
import json
import math
import statistics
from pathlib import PurePath

DATA_FORMATS = {".csv", ".json"}
CODE_FORMATS = {".py", ".js", ".ts", ".sql"}
MAX_ANALYSIS_BYTES = 4 * 1024 * 1024
MAX_ROWS = 10_000
MAX_COLUMNS = 100


class AnalysisError(ValueError):
    pass


def supported(name: str) -> bool:
    return PurePath(name).suffix.lower() in DATA_FORMATS | CODE_FORMATS


def table(name: str, data: bytes) -> tuple[list[str], list[dict]]:
    if len(data) > MAX_ANALYSIS_BYTES:
        raise AnalysisError("Choose a dataset of 4 MiB or less.")
    text = data.decode("utf-8-sig")
    try:
        if PurePath(name).suffix.lower() == ".csv":
            reader = csv.reader(io.StringIO(text, newline=""), strict=True)
            headers = next(reader, [])
            rows = []
            if not headers or len(headers) > MAX_COLUMNS or len(set(headers)) != len(headers) or not all(headers):
                raise AnalysisError("CSV needs 1 to 100 unique, nonempty column headers.")
            for cells in reader:
                if not cells:
                    continue
                if len(cells) != len(headers):
                    raise AnalysisError(f"CSV row near line {reader.line_num} has a different number of columns.")
                if len(rows) >= MAX_ROWS:
                    raise AnalysisError("Choose a dataset with at most 10,000 records.")
                rows.append(dict(zip(headers, cells, strict=True)))
        else:
            def reject_constant(value):
                raise AnalysisError("JSON numeric values must be finite.")

            def finite_float(value):
                result = float(value)
                return result if math.isfinite(result) else reject_constant(value)

            content = json.loads(text, parse_constant=reject_constant, parse_float=finite_float)
            if isinstance(content, dict):
                content = content.get("rows")
            if not isinstance(content, list) or not all(isinstance(row, dict) for row in content):
                raise AnalysisError("Use a JSON array of records or an object with a rows array.")
            if len(content) > MAX_ROWS:
                raise AnalysisError("Choose a dataset with at most 10,000 records.")
            headers = list(dict.fromkeys(key for row in content for key in row))
            if not 0 < len(headers) <= MAX_COLUMNS or not all(headers):
                raise AnalysisError("JSON needs 1 to 100 nonempty column names.")
            rows = content
    except (csv.Error, json.JSONDecodeError, RecursionError) as error:
        raise AnalysisError("The dataset could not be parsed.") from error
    return headers, rows


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _preview(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value[:240]
    try:
        return json.dumps(value, ensure_ascii=False)[:240]
    except (ValueError, RecursionError):
        return "[value]"


def _program(source: bytes, python: bool) -> dict:
    text = source.decode("utf-8-sig")
    lines = text.splitlines()
    symbols = []
    issue = None
    if python:
        try:
            tree = ast.parse(text)
        except (SyntaxError, RecursionError) as error:
            issue = f"Unable to inspect Python syntax near line {getattr(error, 'lineno', None) or 1}."
        else:
            for item in tree.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    symbols.append({"label": item.name, "line": item.lineno,
                                    "kind": "class" if isinstance(item, ast.ClassDef) else "function"})
                elif isinstance(item, (ast.Import, ast.ImportFrom)):
                    symbols.append({"label": ", ".join(name.name for name in item.names)[:160],
                                    "line": item.lineno, "kind": "import"})
    return {"kind": "code", "lines": len(lines), "symbols": symbols[:200], "issue": issue, "preview": "\n".join(lines[:240])}


def _statistics(values: list[float]) -> dict:
    scale = max(abs(value) for value in values) or 1.0
    scaled = [value / scale for value in values]
    low, high = min(scaled), max(scaled)
    width = high - low
    bins = [0] * (8 if width else 1)
    for value in scaled:
        pos = min(int(float(len(bins)) * (value - low) / width), len(bins) - 1) if width else 0
        bins[pos] += 1
    return {
        "min": min(values), "max": max(values), "mean": statistics.fmean(scaled) * scale,
        "median": statistics.median(scaled) * scale, "stddev": min(statistics.pstdev(scaled), 1.0) * scale,
        "bins": bins,
    }


def inspect(name: str, source: bytes) -> dict:
    if len(source) > MAX_ANALYSIS_BYTES:
        raise AnalysisError("Choose a file of 4 MiB or less.")
    suffix = PurePath(name).suffix.lower()
    if suffix in CODE_FORMATS:
        return _program(source, suffix == ".py")
    headers, rows = table(name, source)
    columns = []
    for header in headers:
        present = [row[header] for row in rows if header in row and row[header] not in ("", None)]
        numeric = [number for value in present if (number := _number(value)) is not None]
        profile = {"name": header, "filled": len(present), "missing": len(rows) - len(present), "numeric": len(numeric)}
        if numeric and len(numeric) == len(present):
            profile["stats"] = _statistics(numeric)
        columns.append(profile)
    return {
        "kind": "dataset", "rows": len(rows), "columns": columns,
        "preview": [[_preview(row.get(key)) for key in headers] for row in rows[:25]],
    }
