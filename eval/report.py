import json
from datetime import datetime
from typing import Any

def print_report(results: list[dict]) -> dict:
    """Print a formatted terminal report and return summary dict."""
    # Group by category
    categories = {}
    for r in results:
        cat = r["category"]
        if cat not in categories:
            categories[cat] = {"passed": 0, "total": 0, "failures": []}
        categories[cat]["total"] += 1
        if r["passed"]:
            categories[cat]["passed"] += 1
        else:
            categories[cat]["failures"].append(r)
    
    # Display names
    display = {
        "execution_accuracy": "Execution Accuracy",
        "clarification": "Clarification Routing",
        "safety": "Safety Rejection",
    }
    
    total_passed = sum(c["passed"] for c in categories.values())
    total_cases = sum(c["total"] for c in categories.values())
    
    print("\n" + "═" * 55)
    print("  Text2SQL Evaluation Report")
    print("  " + datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("═" * 55)
    
    for cat_key, cat_data in categories.items():
        name = display.get(cat_key, cat_key)
        p, t = cat_data["passed"], cat_data["total"]
        pct = (p / t * 100) if t > 0 else 0
        bar = "█" * int(pct // 5) + "░" * (20 - int(pct // 5))
        print(f"  {name:.<30} {p:>2}/{t:<2} ({pct:5.1f}%) {bar}")
    
    print("─" * 55)
    overall_pct = (total_passed / total_cases * 100) if total_cases > 0 else 0
    print(f"  {'Overall Score':.<30} {total_passed:>2}/{total_cases:<2} ({overall_pct:5.1f}%)")
    print("═" * 55)
    
    # Print failures
    all_failures = [r for r in results if not r["passed"]]
    if all_failures:
        print("\n  FAILURES:")
        for f in all_failures:
            print(f"  ✗ {f['id']}: \"{f['question'][:50]}\" — {f['reason']}")
    else:
        print("\n  ✓ All tests passed!")
    print()
    
    summary = {
        "timestamp": datetime.now().isoformat(),
        "total_passed": total_passed,
        "total_cases": total_cases,
        "overall_pct": round(overall_pct, 1),
        "categories": {
            cat_key: {
                "passed": cat_data["passed"],
                "total": cat_data["total"],
                "pct": round((cat_data["passed"] / cat_data["total"] * 100) if cat_data["total"] > 0 else 0, 1),
            }
            for cat_key, cat_data in categories.items()
        },
        "failures": [
            {"id": f["id"], "question": f["question"], "reason": f["reason"]}
            for f in all_failures
        ],
    }
    return summary


def save_report(summary: dict, path: str):
    """Save the summary as a JSON file."""
    with open(path, "w") as f:
        json.dump(summary, f, indent=2)
    print(f"  Report saved to {path}")
