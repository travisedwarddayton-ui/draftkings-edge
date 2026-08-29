"""Champion/Challenger model registry over the DocStore.

The promotion *decision* lives here as a pure function; persistence is the
DocStore `model_registry` collection. Full lineage is kept (retired challengers
are never deleted) so the learn history is auditable (rule #7)."""

from __future__ import annotations

from ..contracts import ModelRecord, ModelStatus
from ..models.base import ProbabilityModel
from ..models.baseline import DevigPlattModel
from ..storage.base import DocStore

_KIND_REGISTRY: dict[str, type[ProbabilityModel]] = {
    DevigPlattModel.kind: DevigPlattModel,
}


class ModelRegistry:
    def __init__(self, store: DocStore, kind: str = DevigPlattModel.kind):
        self.store = store
        self.kind = kind

    def champion(self) -> ProbabilityModel:
        rec = self.store.find_one("model_registry",
                                  {"kind": self.kind, "status": ModelStatus.CHAMPION.value})
        if not rec:
            # bootstrap identity champion (starts at the market's fair line)
            seed = ModelRecord(version="champion-0", kind=self.kind,
                               params=DevigPlattModel("champion-0").params(),
                               status=ModelStatus.CHAMPION)
            self.store.upsert("model_registry",
                              {"kind": self.kind, "status": ModelStatus.CHAMPION.value},
                              seed.model_dump())
            rec = seed.model_dump()
        cls = _KIND_REGISTRY[rec["kind"]]
        return cls.from_params(rec["version"], rec["params"])

    def save_challenger(self, rec: ModelRecord) -> None:
        self.store.upsert("model_registry", {"version": rec.version}, rec.model_dump())

    def promote(self, challenger: ModelRecord) -> None:
        """Demote current champion → retired, set challenger → champion."""
        champ = self.store.find_one("model_registry",
                                    {"kind": self.kind, "status": ModelStatus.CHAMPION.value})
        if champ:
            self.store.upsert("model_registry", {"version": champ["version"]},
                              {**champ, "status": ModelStatus.RETIRED.value})
        challenger.status = ModelStatus.CHAMPION
        self.store.upsert("model_registry", {"version": challenger.version},
                          challenger.model_dump())


def should_promote(champion_holdout: dict[str, float],
                   challenger_holdout: dict[str, float],
                   logloss_margin: float, clv_tolerance: float) -> tuple[bool, str]:
    """Gate: promote iff challenger beats champion on out-of-sample log-loss by a
    margin AND does not worsen mean CLV beyond tolerance. Returns (decision, reason)."""
    c_ll = champion_holdout.get("log_loss")
    n_ll = challenger_holdout.get("log_loss")
    if c_ll is None or n_ll is None:
        return False, "insufficient holdout metrics"
    if n_ll > c_ll - logloss_margin:
        return False, f"log_loss not improved enough ({n_ll:.4f} vs {c_ll:.4f}, margin {logloss_margin})"
    clv_drop = champion_holdout.get("clv_mean", 0.0) - challenger_holdout.get("clv_mean", 0.0)
    if clv_drop > clv_tolerance:
        return False, f"CLV worsened by {clv_drop:.4f} > tol {clv_tolerance}"
    return True, f"log_loss {n_ll:.4f} < {c_ll:.4f}-{logloss_margin}; CLV ok"
