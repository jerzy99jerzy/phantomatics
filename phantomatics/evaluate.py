"""Cluster recovery evaluation against a known positive (ground truth).

Metric: best-matching detected cluster by Jaccard -> precision / recall / F1
on account membership. This measures coordination detection ONLY - attribution
is evaluated separately, human-in-the-loop, never end-to-end (design rule).
"""

import json
from dataclasses import dataclass
from pathlib import Path

from .detect import Cluster


@dataclass
class Recovery:
    truth_size: int
    matched_cluster_id: int | None
    detected_size: int
    jaccard: float
    precision: float
    recall: float
    f1: float
    false_positives: list[str]   # in detected, not in truth
    false_negatives: list[str]   # in truth, not detected


def evaluate(clusters: list[Cluster], truth_path: str) -> Recovery:
    truth = set(json.loads(Path(truth_path).read_text())["cluster_accounts"])
    best, best_j = None, -1.0
    for c in clusters:
        s = set(c.accounts)
        j = len(s & truth) / len(s | truth) if (s | truth) else 0.0
        if j > best_j:
            best, best_j = c, j

    if best is None:
        return Recovery(len(truth), None, 0, 0.0, 0.0, 0.0, 0.0, [], sorted(truth))

    s = set(best.accounts)
    tp = len(s & truth)
    precision = tp / len(s) if s else 0.0
    recall = tp / len(truth) if truth else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return Recovery(
        truth_size=len(truth),
        matched_cluster_id=best.cluster_id,
        detected_size=len(s),
        jaccard=round(best_j, 4),
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        false_positives=sorted(s - truth),
        false_negatives=sorted(truth - s),
    )
