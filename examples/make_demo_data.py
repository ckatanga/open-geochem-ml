"""
Create a SYNTHETIC Copperbelt-style drilling dataset with known true grades.

No real assays, holes or locations. The true values are saved so the pipeline can be scored.
"""
import csv
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parent / "synthetic"
SEED = 7


def write(name: str, header: list[str], rows: list[list]) -> None:
    with (DATA / name).open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def shown(value: float, low: float, high: float, digits: int) -> str:
    if value < low:
        return f"<{low:g}"
    if value > high:
        return f">{high:g}"
    return f"{value:.{digits}f}"


def main() -> None:
    DATA.mkdir(exist_ok=True)
    rng = np.random.default_rng(SEED)
    samples, truth, rows = [], [], {"JOB1": [], "JOB2": []}
    aqua, ore = [], []
    n = 0
    for h in range(12):
        hole, job = f"SYN{h + 1:02d}", "JOB1" if h < 6 else "JOB2"
        lat, lon = -12.60 + 0.004 * (h // 4), 27.90 + 0.004 * (h % 4)
        ore_top = rng.uniform(60, 110)
        for k in range(20):
            top = 10.0 * k
            n += 1
            sid = f"SYN_{n:04d}"
            in_ore = ore_top <= top < ore_top + 30
            lith = "ORE_SHALE" if in_ore else ("ARENITE" if top > ore_top else "DOLOMITE")
            cu = rng.lognormal(np.log(18000 if in_ore else 60), 0.6)
            co = rng.lognormal(np.log(900 if in_ore else 15), 0.5)
            fe = rng.normal(3.5 if in_ore else 2.2, 0.4)
            au = rng.lognormal(np.log(0.02 if in_ore else 0.002), 0.7)
            samples.append([sid, "SYNTHETIC", "drill_core", lat, lon, 1250, hole, top, top + 10, "", "", lith])
            truth.append([sid, f"{cu:.2f}", f"{co:.2f}", f"{fe * 1e4:.1f}", f"{au:.5f}"])
            m = cu * rng.normal(1, 0.02)
            rows[job].append([sid, shown(m, 1, 10000, 0), shown(co * rng.normal(1, 0.02), 0.5, 10000, 1),
                              f"{fe:.2f}" if rng.random() > 0.03 else "NSS", shown(au * 1000, 5, 10000, 0)])
            if m > 10000:
                ore.append([sid, f"{cu / 1e4 * rng.normal(1, 0.01):.3f}"])
            if h < 3:  # an older partial digest that under-reports
                aqua.append([sid, shown(cu * 0.7, 1, 10000, 0), f"{fe * 0.6:.2f}"])

    for job, blank in (("JOB1", 3), ("JOB2", 240)):  # JOB2 has a contaminated blank
        std, blk, dup = f"{job}_STD", f"{job}_BLK", f"{job}_DUP"
        parent = rows[job][5]
        samples += [
            [std, "SYNTHETIC", "crm", "", "", "", "", "", "", "SYN-CRM-1", "", ""],
            [blk, "SYNTHETIC", "blank", "", "", "", "", "", "", "", "", ""],
            [dup, "SYNTHETIC", "pulp_duplicate", "", "", "", "", "", "", "", parent[0], ""],
        ]
        rows[job] += [[std, "5060", "251.0", "4.10", "101"], [blk, str(blank), "<0.5", "0.05", "<5"], [dup, f"{float(parent[1]) * 1.03:.0f}", *parent[2:]]]

    # The follow-up batches carry their own controls. Without them nothing supports the ore grades.
    for job, batch, crm, std, blank, scale in (
        ("JOB3", ore, "SYN-CRM-2", ["2.016"], ["<0.001"], 1.01), ("JOB4", aqua, "SYN-CRM-1", ["3460", "2.50"], ["2", "<0.01"], 1.02),
    ):
        parent = batch[5]
        samples += [
            [f"{job}_STD", "SYNTHETIC", "crm", "", "", "", "", "", "", crm, "", ""],
            [f"{job}_BLK", "SYNTHETIC", "blank", "", "", "", "", "", "", "", "", ""],
            [f"{job}_DUP", "SYNTHETIC", "pulp_duplicate", "", "", "", "", "", "", "", parent[0], ""],
        ]
        digits = 3 if job == "JOB3" else 0
        batch += [[f"{job}_STD", *std], [f"{job}_BLK", *blank], [f"{job}_DUP", f"{float(parent[1]) * scale:.{digits}f}", *parent[2:]]]

    write("samples.csv", ["sample_id", "project_id", "sample_type", "latitude", "longitude", "elevation_m",
                          "hole_id", "from_m", "to_m", "crm_id", "parent_sample_id", "lithology_code"], samples)
    header = ["SampleID", "Cu_ppm", "Co_ppm", "Fe_%", "Au (ppb)"]
    write("JOB1_four_acid.csv", header, rows["JOB1"])
    write("JOB2_four_acid.csv", header, rows["JOB2"])
    write("JOB3_ore_grade.csv", ["SampleID", "Cu_%"], ore)
    write("JOB4_aqua_regia.csv", ["SampleID", "Cu ppm", "Fe %"], aqua)
    write("methods.csv", ["method_code", "lab_name", "digestion_type", "instrument", "rank_priority", "is_near_total"], [
        ["SYN-4A", "Synthetic Lab", "4_acid", "ICP-MS", 10, "true"],
        ["SYN-OG", "Synthetic Lab", "4_acid", "ICP-OES", 20, "true"],
        ["SYN-AR", "Synthetic Lab", "aqua_regia", "ICP-MS", 50, "false"],
    ])
    write("crms.csv", ["crm_id", "element", "certified_ppm", "sd_ppm", "method_code"],
          [["SYN-CRM-1", "Cu", 5000, 100, "SYN-4A"], ["SYN-CRM-1", "Co", 250, 8, "SYN-4A"],
           ["SYN-CRM-1", "Cu", 3500, 90, "SYN-AR"], ["SYN-CRM-2", "Cu", 20000, 300, "SYN-OG"]])
    write("blank_limits.csv", ["element", "max_ppm"], [["Cu", 10], ["Co", 5], ["Fe", 1000], ["Au", 0.02]])
    write("truth.csv", ["sample_id", "Cu_ppm", "Co_ppm", "Fe_ppm", "Au_ppm"], truth)


if __name__ == "__main__":
    main()
