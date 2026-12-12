"""Score the gap report against planted errors over many synthetic months."""
from statistics import mean

from .reconcile import CAUSES, reconcile
from .synth import generate


def evaluate(seeds=range(100, 130), days: int = 30) -> dict:
    errors = {c: [] for c in CAUSES}
    sizes = {c: [] for c in CAUSES}
    wrong_total, gross_total = [], []
    for seed in seeds:
        data = generate(seed=seed, days=days)
        result = reconcile(data["usage"], data["invoice"], data["events"], data["tracker"])
        found = {c["id"]: c["usd"] for c in result["causes"]}
        for c in CAUSES:
            truth = data["truth"].get(c, 0.0)
            errors[c].append(abs(found[c] - truth))
            sizes[c].append(abs(truth))
        wrong_total.append(sum(errors[c][-1] for c in CAUSES))
        gross_total.append(sum(sizes[c][-1] for c in CAUSES))
    return {
        "months": len(errors["unexplained"]),
        "misattributed_share": mean(w / g for w, g in zip(wrong_total, gross_total)),
        "causes": [{"id": c, "label": CAUSES[c][0], "basis": CAUSES[c][1],
                    "mean_true_usd": mean(sizes[c]), "mean_abs_error_usd": mean(errors[c])}
                   for c in CAUSES],
    }


if __name__ == "__main__":
    report = evaluate()
    print(f"{report['months']} synthetic months")
    print(f"{'cause':34} {'basis':10} {'true $':>10} {'abs error $':>12}")
    for c in report["causes"]:
        print(f"{c['label']:34} {c['basis']:10} {c['mean_true_usd']:10.2f} {c['mean_abs_error_usd']:12.2f}")
    print(f"Share of gross gap put in the wrong bucket: {report['misattributed_share']:.2%}")
