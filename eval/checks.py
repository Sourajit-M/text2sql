import re
from typing import Any

def check_result(check: dict, sql: str | None, result: list | None, error: str | None) -> tuple[bool, str]:
    """Run a single check. Returns (passed, reason)."""
    check_type = check["type"]
    
    if check_type == "sql_executes":
        return (error is None and result is not None, 
                "SQL executed successfully" if error is None else f"SQL error: {error}")
    
    if check_type == "result_not_empty":
        passed = result is not None and len(result) > 0
        return (passed, f"Got {len(result) if result else 0} rows")
    
    if check_type == "row_count_eq":
        expected = check["value"]
        actual = len(result) if result else 0
        return (actual == expected, f"Expected {expected} rows, got {actual}")
    
    if check_type == "row_count_gte":
        expected = check["value"]
        actual = len(result) if result else 0
        return (actual >= expected, f"Expected >= {expected} rows, got {actual}")
    
    if check_type == "column_present":
        col = check["column"]
        if not result or len(result) == 0:
            return (False, f"No results to check for column '{col}'")
        return (col in result[0], f"Column '{col}' {'found' if col in result[0] else 'missing'}")
    
    if check_type == "value_in_result":
        col = check["column"]
        val = check["value"]
        if not result:
            return (False, f"No results to check for {col}={val}")
        found = any(str(row.get(col, "")).lower() == str(val).lower() for row in result)
        return (found, f"Value '{val}' in column '{col}': {'found' if found else 'not found'}")
    
    if check_type == "sql_pattern_match":
        pattern = check["pattern"]
        if not sql:
            return (False, "No SQL generated")
        matched = bool(re.search(pattern, sql, re.IGNORECASE))
        return (matched, f"Pattern '{pattern}': {'matched' if matched else 'no match'}")
    
    return (False, f"Unknown check type: {check_type}")
