import json
import pandas as pd
import xgboost as xgb
import lightgbm as lgb
from sklearn.ensemble import RandomForestClassifier, VotingClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.preprocessing import RobustScaler
import joblib
from src.config import DATA_PROCESSED, MODEL_DIR, FEATURE_COLUMNS, PROJECT_ROOT
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def train_ensemble():
    logger.info("Loading processed dataset...")
    df = pd.read_csv(DATA_PROCESSED / "full_df.csv")

    # Fold in analyst-labelled flows collected from the dashboard's feedback buttons.
    feedback_path = PROJECT_ROOT / "data" / "feedback.csv"
    if feedback_path.exists():
        fb = pd.read_csv(feedback_path)
        fb = fb.dropna(subset=FEATURE_COLUMNS + ["binary_label"])
        if len(fb):
            logger.info(f"Adding {len(fb)} analyst feedback samples to the training set.")
            df = pd.concat([df[FEATURE_COLUMNS + ["binary_label"]], fb[FEATURE_COLUMNS + ["binary_label"]]], ignore_index=True)

    X = df[FEATURE_COLUMNS].values
    y = df["binary_label"].values

    # Split BEFORE scaling: fitting the scaler on all rows leaks test-set statistics into training.
    X_train_raw, X_test_raw, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42, stratify=y)

    logger.info("Scaling features...")
    scaler = RobustScaler()
    X_train = scaler.fit_transform(X_train_raw)
    X_test = scaler.transform(X_test_raw)
    
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    # Save the scaler so the pipeline can use it
    joblib.dump(scaler, MODEL_DIR / "scaler.pkl")

    logger.info("Initializing models...")
    xgb_clf = xgb.XGBClassifier(n_estimators=100, max_depth=6, learning_rate=0.1, random_state=42, n_jobs=-1)
    lgb_clf = lgb.LGBMClassifier(n_estimators=100, max_depth=6, learning_rate=0.1, random_state=42, n_jobs=-1)
    rf_clf = RandomForestClassifier(n_estimators=100, max_depth=10, random_state=42, n_jobs=-1)

    logger.info("Creating Voting Ensemble (Hard Voting)...")
    ensemble = VotingClassifier(
        estimators=[
            ('xgb', xgb_clf),
            ('lgb', lgb_clf),
            ('rf', rf_clf)
        ],
        voting='hard' # Majority wins
    )

    logger.info("Training Ensemble Model (this may take a few minutes)...")
    ensemble.fit(X_train, y_train)
    
    y_pred = ensemble.predict(X_test)
    metrics = {
        "accuracy": float(accuracy_score(y_test, y_pred)),
        "f1_score": float(f1_score(y_test, y_pred)),
        "precision": float(precision_score(y_test, y_pred)),
        "recall": float(recall_score(y_test, y_pred)),
    }
    logger.info(f"Ensemble hold-out metrics: {json.dumps(metrics)}")
    # The dashboard and PDF report read these, so they always reflect the model that is deployed.
    with open(MODEL_DIR / "metrics.json", "w") as f:
        json.dump(metrics, f, indent=4)

    logger.info("Saving Ensemble Model...")
    joblib.dump(ensemble, MODEL_DIR / "ensemble_model.pkl")
    logger.info(f"Model saved to {MODEL_DIR / 'ensemble_model.pkl'}")

if __name__ == "__main__":
    train_ensemble()
