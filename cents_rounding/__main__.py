"""Run a small built-in synthetic demo: ``python3 -m cents_rounding``."""

from fractions import Fraction

from . import round_cost_matrix


def main() -> None:
    matrix = {
        "D01": {"P01": "0.6", "P02": "-1.2"},
        "D02": {"P01": "2.5", "P02": "-0.3"},
    }
    result = round_cost_matrix(matrix)
    print("ok:", result.ok)
    print("row_keys:", result.row_keys)
    print("col_keys:", result.col_keys)
    for rec in result.to_records():
        print(rec)
    print("row totals:", result.row_totals)
    print("col totals:", result.col_totals)
    print("total abs error:", result.total_abs_error)

    conflict = round_cost_matrix(
        {"D01": {"P01": "0.6"}},
        fixed_row_totals={"D01": 1},
        fixed_col_totals={"P01": 1},
        locked={("D01", "P01"): 0},
    )
    print("\nconflict ok:", conflict.ok)
    print("reason:", conflict.reason)
    for item in conflict.conflicts:
        print(" -", item.kind, item.cid)
        print("   ", item.message)


if __name__ == "__main__":
    main()
