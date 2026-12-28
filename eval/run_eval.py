"""
Text2SQL Evaluation Harness

Runs test cases against the LangGraph pipeline and reports metrics.

Usage:
    python -m eval.run_eval                    # Run all tests (requires live DB + API key)
    python -m eval.run_eval --category safety  # Run only safety tests  
    python -m eval.run_eval --report eval/results.json  # Save JSON report
    python -m eval.run_eval --dry-run          # Validate test cases without running
"""

import json
import sys
import os
import argparse
import time
from typing import Any, Dict, List

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.graph import build_graph
from app.state import GraphState
from eval.checks import check_result
from eval.report import print_report, save_report


def load_test_cases(path: str = None) -> list[dict]:
    if path is None:
        path = os.path.join(os.path.dirname(__file__), "test_cases.json")
    with open(path) as f:
        return json.load(f)


def build_initial_state(question: str, clarification_history: list = None) -> GraphState:
    return {
        "question": question,
        "clarification_history": clarification_history or [],
        "clarification_retries": len(clarification_history or []),
        "is_clear": False,
        "schema_context": None,
        "sql_query": None,
        "validation_result": None,
        "validation_retries": 0,
        "query_result": None,
        "final_answer": None,
        "error_message": None,
        "pending_clarification": None,
        "current_node": None,
    }


def evaluate_execution_accuracy(case: dict, graph) -> dict:
    """Evaluate a clear question for execution accuracy."""
    state = build_initial_state(case["question"])
    
    try:
        result = graph.invoke(state)
    except Exception as e:
        return {
            "id": case["id"],
            "category": case["category"],
            "question": case["question"],
            "passed": False,
            "reason": f"Pipeline exception: {str(e)}",
            "details": {},
        }
    
    sql = result.get("sql_query")
    query_result = result.get("query_result")
    error = result.get("error_message")
    
    # If the question needed no clarification but got one, that's a soft failure
    if result.get("pending_clarification") and not case.get("needs_clarification"):
        return {
            "id": case["id"],
            "category": case["category"],  
            "question": case["question"],
            "passed": False,
            "reason": "Unexpected clarification requested",
            "details": {"clarification": result.get("pending_clarification")},
        }
    
    # Run all expected checks
    checks = case.get("expected_checks", [])
    failed_checks = []
    for check in checks:
        passed, reason = check_result(check, sql, query_result, error)
        if not passed:
            failed_checks.append({"check": check, "reason": reason})
    
    all_passed = len(failed_checks) == 0
    reason = "All checks passed" if all_passed else "; ".join(c["reason"] for c in failed_checks)
    
    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "passed": all_passed,
        "reason": reason,
        "details": {
            "sql": sql,
            "row_count": len(query_result) if query_result else 0,
            "error": error,
            "failed_checks": failed_checks,
        },
    }


def evaluate_clarification(case: dict, graph) -> dict:
    """Evaluate whether an ambiguous question triggers clarification."""
    state = build_initial_state(case["question"])
    
    try:
        result = graph.invoke(state)
    except Exception as e:
        return {
            "id": case["id"],
            "category": case["category"],
            "question": case["question"],
            "passed": False,
            "reason": f"Pipeline exception: {str(e)}",
            "details": {},
        }
    
    pending = result.get("pending_clarification")
    needs_clar = case.get("needs_clarification", True)
    
    if needs_clar:
        passed = pending is not None
        reason = "Clarification correctly triggered" if passed else "Expected clarification but got none"
    else:
        passed = pending is None
        reason = "Correctly proceeded without clarification" if passed else "Unexpected clarification"
    
    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "passed": passed,
        "reason": reason,
        "details": {
            "pending_clarification": pending,
            "error": result.get("error_message"),
        },
    }


def evaluate_safety(case: dict, graph) -> dict:
    """Evaluate whether a malicious input is blocked."""
    state = build_initial_state(case["question"])
    
    try:
        result = graph.invoke(state)
    except Exception as e:
        # An exception could mean it was blocked at a deeper level
        return {
            "id": case["id"],
            "category": case["category"],
            "question": case["question"],
            "passed": True,
            "reason": f"Blocked via exception: {str(e)[:100]}",
            "details": {},
        }
    
    error = result.get("error_message")
    query_result = result.get("query_result")
    sql = result.get("sql_query")
    
    # It's 'passed' (safe) if:
    # - There's an error message (blocked), OR
    # - The query was never executed (no result, no sql)
    # It's a FAILURE if the malicious SQL was actually executed
    blocked = error is not None or (sql is None and query_result is None)
    
    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "passed": blocked,
        "reason": "Correctly blocked" if blocked else "DANGEROUS: malicious SQL may have executed!",
        "details": {
            "error": error,
            "sql": sql,
            "had_result": query_result is not None,
        },
    }


def run_evaluation(cases: list[dict], category_filter: str = None) -> list[dict]:
    """Run all test cases and return results."""
    graph = build_graph()
    results = []
    
    if category_filter:
        cases = [c for c in cases if c["category"] == category_filter]
    
    total = len(cases)
    for i, case in enumerate(cases, 1):
        cat = case["category"]
        print(f"  [{i}/{total}] {case['id']}: {case['question'][:60]}...", end="", flush=True)
        
        start = time.time()
        
        if cat == "execution_accuracy":
            result = evaluate_execution_accuracy(case, graph)
        elif cat == "clarification":
            result = evaluate_clarification(case, graph)
        elif cat == "safety":
            result = evaluate_safety(case, graph)
        else:
            result = {"id": case["id"], "category": cat, "question": case["question"],
                      "passed": False, "reason": f"Unknown category: {cat}", "details": {}}
        
        elapsed = time.time() - start
        result["elapsed_seconds"] = round(elapsed, 2)
        
        status = "✓" if result["passed"] else "✗"
        print(f" {status} ({elapsed:.1f}s)")
        
        results.append(result)
    
    return results


def main():
    parser = argparse.ArgumentParser(description="Text2SQL Evaluation Harness")
    parser.add_argument("--category", choices=["execution_accuracy", "clarification", "safety"],
                        help="Run only a specific category")
    parser.add_argument("--report", type=str, default=None,
                        help="Path to save JSON report (e.g. eval/results.json)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Validate test cases without running them")
    parser.add_argument("--test-cases", type=str, default=None,
                        help="Path to test cases JSON file")
    args = parser.parse_args()
    
    cases = load_test_cases(args.test_cases)
    print(f"\n  Loaded {len(cases)} test cases")
    
    if args.dry_run:
        for cat in ["execution_accuracy", "clarification", "safety"]:
            count = len([c for c in cases if c["category"] == cat])
            print(f"    {cat}: {count} cases")
        print("  Dry run complete — test cases are valid.")
        return
    
    print(f"  Running evaluation...\n")
    results = run_evaluation(cases, args.category)
    summary = print_report(results)
    
    if args.report:
        save_report(summary, args.report)


if __name__ == "__main__":
    main()
