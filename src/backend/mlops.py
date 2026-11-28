import asyncio
import csv
import logging
from src.config import PROJECT_ROOT, FEATURE_COLUMNS

logger = logging.getLogger(__name__)

# Analyst-labelled flows. They are merged into the training set by
# src/ml/ensemble_model.py the next time the model is retrained.
FEEDBACK_CSV = PROJECT_ROOT / "data" / "feedback.csv"
_write_lock = asyncio.Lock()


def _append_sample(clean: dict, label: int, threat_id):
    FEEDBACK_CSV.parent.mkdir(parents=True, exist_ok=True)
    new_file = not FEEDBACK_CSV.exists() or FEEDBACK_CSV.stat().st_size == 0
    with open(FEEDBACK_CSV, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["threat_id", *FEATURE_COLUMNS, "binary_label"])
        if new_file:
            writer.writeheader()
        writer.writerow({"threat_id": threat_id, **clean, "binary_label": label})


async def retrain_model_incremental(feedback_data):
    """
    Record an analyst's true/false-positive verdict as a labelled training sample.

    The deployed model is a hard-voting ensemble (XGBoost + LightGBM + RandomForest),
    which cannot be updated one sample at a time - the previous implementation tried to
    call xgb.train(xgb_model=<VotingClassifier>), which always failed, and would have
    overwritten the ensemble with a bare Booster that the pipeline cannot use. Instead the
    sample is queued in data/feedback.csv and picked up by `python -m src.ml.ensemble_model`.
    """
    try:
        features = feedback_data.get("features")
        if not isinstance(features, dict) or not features:
            logger.warning("No features provided for feedback sample; nothing recorded")
            return

        clean = {}
        for col in FEATURE_COLUMNS:
            try:
                val = float(features.get(col, 0.0))
            except (TypeError, ValueError):
                val = 0.0
            clean[col] = 1e9 if val == float("inf") else val

        # Label is 1 for threat, 0 for benign
        label = 1 if feedback_data.get("is_true_positive", True) else 0

        async with _write_lock:
            await asyncio.to_thread(_append_sample, clean, label, feedback_data.get("threat_id"))
        logger.info(f"Feedback sample queued for next retrain (threat_id={feedback_data.get('threat_id')}, label={label})")
    except Exception as e:
        logger.error(f"Error recording feedback sample: {e}")
