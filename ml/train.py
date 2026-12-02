"""
Retrain every model used by the Hotel & Accommodation Management System and
save them to ``ml/models/``.

    python ml/train.py                 # full run
    python ml/train.py --quick         # smaller grids, for a fast smoke test
    python ml/train.py --csv path.csv  # train from a different CSV

The notebook ``ml/hotel_ml_analysis.ipynb`` walks through the same work with
explanations and plots; this script is the headless version you run whenever
the dataset changes.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    f1_score,
    mean_absolute_error,
    mean_squared_error,
    precision_score,
    r2_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import GridSearchCV, train_test_split

sys.path.insert(0, str(Path(__file__).resolve().parent))

import core  # noqa: E402

CANCELLATION_MODEL_PATH = core.MODEL_DIR / "cancellation_model.joblib"
ADR_MODEL_PATH = core.MODEL_DIR / "adr_model.joblib"
OCCUPANCY_MODEL_PATH = core.MODEL_DIR / "occupancy_model.joblib"

#: joblib compression level for the saved models.
#:
#: An unconstrained Random Forest on 69,000 rows is enormous -- the tuned
#: cancellation model is close to 500 MB uncompressed. Level 3 cuts that about
#: fivefold with no effect on the predictions at all; the only cost is a
#: slightly slower load, paid once per process because the service caches it.
COMPRESS = 3

#: The occupancy test set is the last few months of the series. A random split
#: would let the model see the future while predicting the past.
OCCUPANCY_TEST_MONTHS = 4


def log(message: str) -> None:
    print(f"[train] {message}", flush=True)


def rmse(y_true, y_pred) -> float:
    return float(np.sqrt(mean_squared_error(y_true, y_pred)))


# --------------------------------------------------------------------------
# 1. Cancellation prediction
# --------------------------------------------------------------------------
def train_cancellation(df: pd.DataFrame, quick: bool = False) -> dict:
    log("training cancellation models")

    features = core.CANCEL_NUMERIC + core.CANCEL_CATEGORICAL
    X = df[features]
    y = df["is_canceled"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=core.RANDOM_STATE, stratify=y
    )

    candidates = core.build_classifiers()
    if quick:
        candidates = {
            name: pipe
            for name, pipe in candidates.items()
            if name in {"Logistic Regression", "Decision Tree", "Random Forest"}
        }

    results = []
    for name, pipeline in candidates.items():
        started = time.time()
        pipeline.fit(X_train, y_train)
        pred = pipeline.predict(X_test)
        proba = pipeline.predict_proba(X_test)[:, 1]
        results.append(
            {
                "model": name,
                "train_accuracy": accuracy_score(y_train, pipeline.predict(X_train)),
                "accuracy": accuracy_score(y_test, pred),
                "precision": precision_score(y_test, pred, zero_division=0),
                "recall": recall_score(y_test, pred, zero_division=0),
                "f1": f1_score(y_test, pred, zero_division=0),
                "roc_auc": roc_auc_score(y_test, proba),
                "fit_seconds": round(time.time() - started, 1),
            }
        )
        log(
            f"  {name:24s} acc={results[-1]['accuracy']:.4f} "
            f"auc={results[-1]['roc_auc']:.4f} ({results[-1]['fit_seconds']}s)"
        )

    comparison = pd.DataFrame(results).sort_values("roc_auc", ascending=False)
    best_name = str(comparison.iloc[0]["model"])
    log(f"  best by ROC-AUC: {best_name}")

    # --- Tune the winner -------------------------------------------------
    # Small grids on purpose: this has to stay runnable on a student laptop.
    grids = {
        "Random Forest": {
            "model__n_estimators": [300] if quick else [300, 500],
            "model__max_depth": [None, 20],
            "model__min_samples_leaf": [1, 2],
        },
        "Gradient Boosting": {
            "model__n_estimators": [200] if quick else [200, 400],
            "model__learning_rate": [0.1, 0.05],
            "model__max_depth": [3, 5],
        },
        "Decision Tree": {
            "model__max_depth": [8, 12, 16, None],
            "model__min_samples_leaf": [5, 20, 50],
        },
        "Logistic Regression": {"model__C": [0.1, 1.0, 10.0]},
        "KNN (baseline)": {"model__n_neighbors": [5, 15, 31]},
        "Naive Bayes (baseline)": {},
    }
    grid = grids.get(best_name, {})

    best_pipeline = core.build_classifiers()[best_name]
    tuning = {}
    if grid:
        log(f"  GridSearchCV over {grid}")
        search = GridSearchCV(
            best_pipeline,
            grid,
            scoring="roc_auc",
            cv=3,
            n_jobs=1,  # the forest already uses every core
            verbose=1,
        )
        search.fit(X_train, y_train)
        best_pipeline = search.best_estimator_
        tuning = {
            "best_params": search.best_params_,
            "best_cv_roc_auc": float(search.best_score_),
        }
        log(f"  tuned params: {search.best_params_}")
    else:
        best_pipeline.fit(X_train, y_train)

    tuned_pred = best_pipeline.predict(X_test)
    tuned_proba = best_pipeline.predict_proba(X_test)[:, 1]
    tuned_metrics = {
        "train_accuracy": float(accuracy_score(y_train, best_pipeline.predict(X_train))),
        "accuracy": float(accuracy_score(y_test, tuned_pred)),
        "precision": float(precision_score(y_test, tuned_pred, zero_division=0)),
        "recall": float(recall_score(y_test, tuned_pred, zero_division=0)),
        "f1": float(f1_score(y_test, tuned_pred, zero_division=0)),
        "roc_auc": float(roc_auc_score(y_test, tuned_proba)),
    }
    log(f"  tuned test accuracy={tuned_metrics['accuracy']:.4f} auc={tuned_metrics['roc_auc']:.4f}")

    core.MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "pipeline": best_pipeline,
            "model_name": best_name,
            "numeric_features": core.CANCEL_NUMERIC,
            "categorical_features": core.CANCEL_CATEGORICAL,
            "metrics": tuned_metrics,
            "trained_at": pd.Timestamp.now().isoformat(),
        },
        CANCELLATION_MODEL_PATH,
        compress=COMPRESS,
    )
    log(f"  saved -> {CANCELLATION_MODEL_PATH.name}")

    return {
        "best_model": best_name,
        "comparison": comparison.to_dict(orient="records"),
        "tuning": tuning,
        "metrics": tuned_metrics,
        "n_train": int(len(X_train)),
        "n_test": int(len(X_test)),
    }


# --------------------------------------------------------------------------
# 2. Revenue estimation (predict ADR)
# --------------------------------------------------------------------------
def train_adr(df: pd.DataFrame, quick: bool = False) -> dict:
    log("training revenue (ADR) models")

    # Only bookings that actually happened carry a meaningful realised rate.
    stays = df[df["is_canceled"] == 0]
    features = core.ADR_NUMERIC + core.ADR_CATEGORICAL
    X = stays[features]
    y = stays["adr"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=core.RANDOM_STATE
    )

    candidates = core.build_adr_regressors()
    if quick:
        candidates.pop("Gradient Boosting", None)

    results = []
    best_name, best_pipeline, best_r2 = None, None, -np.inf
    for name, pipeline in candidates.items():
        started = time.time()
        pipeline.fit(X_train, y_train)
        pred = pipeline.predict(X_test)
        row = {
            "model": name,
            "train_r2": float(r2_score(y_train, pipeline.predict(X_train))),
            "r2": float(r2_score(y_test, pred)),
            "rmse": rmse(y_test, pred),
            "mae": float(mean_absolute_error(y_test, pred)),
            "fit_seconds": round(time.time() - started, 1),
        }
        results.append(row)
        log(f"  {name:20s} R2={row['r2']:.4f} RMSE={row['rmse']:.2f} MAE={row['mae']:.2f}")
        if row["r2"] > best_r2:
            best_name, best_pipeline, best_r2 = name, pipeline, row["r2"]

    comparison = pd.DataFrame(results).sort_values("r2", ascending=False)
    log(f"  best by R2: {best_name}")

    metrics = next(r for r in results if r["model"] == best_name)
    joblib.dump(
        {
            "pipeline": best_pipeline,
            "model_name": best_name,
            "numeric_features": core.ADR_NUMERIC,
            "categorical_features": core.ADR_CATEGORICAL,
            "metrics": metrics,
            "median_adr": float(y.median()),
            "trained_at": pd.Timestamp.now().isoformat(),
        },
        ADR_MODEL_PATH,
        compress=COMPRESS,
    )
    log(f"  saved -> {ADR_MODEL_PATH.name}")

    return {
        "best_model": best_name,
        "comparison": comparison.to_dict(orient="records"),
        "metrics": metrics,
        "n_train": int(len(X_train)),
        "n_test": int(len(X_test)),
    }


# --------------------------------------------------------------------------
# 3. Occupancy forecasting
# --------------------------------------------------------------------------
def train_occupancy(raw: pd.DataFrame) -> dict:
    log("training occupancy forecaster")

    # Duplicates are kept here: two identical rows are two rooms that really
    # were sold, and dropping them would understate occupancy.
    source, _ = core.clean(raw, drop_duplicates=False)
    series = core.build_occupancy_series(source)
    series = core.trim_occupancy_series(series, source["arrival_date"].max())
    featured = core.add_occupancy_features(series)

    # Time-based split: train on everything before the cut-off, test on the
    # final months. This is the only split that answers the question we care
    # about -- can it forecast days it has never seen?
    cutoff = featured["date"].max() - pd.DateOffset(months=OCCUPANCY_TEST_MONTHS)
    train = featured[featured["date"] <= cutoff]
    test = featured[featured["date"] > cutoff]
    log(
        f"  train {train['date'].min().date()}..{train['date'].max().date()} ({len(train)} days)  "
        f"test {test['date'].min().date()}..{test['date'].max().date()} ({len(test)} days)"
    )

    feature_cols = core.OCCUPANCY_NUMERIC_FEATURES + core.OCCUPANCY_CATEGORICAL_FEATURES
    pipeline = core.build_occupancy_model()
    pipeline.fit(train[feature_cols], train["occupied_rooms"])

    train_pred = pipeline.predict(train[feature_cols])
    test_pred = pipeline.predict(test[feature_cols])
    metrics = {
        "train_rmse": rmse(train["occupied_rooms"], train_pred),
        "train_mae": float(mean_absolute_error(train["occupied_rooms"], train_pred)),
        "train_r2": float(r2_score(train["occupied_rooms"], train_pred)),
        "rmse": rmse(test["occupied_rooms"], test_pred),
        "mae": float(mean_absolute_error(test["occupied_rooms"], test_pred)),
        "r2": float(r2_score(test["occupied_rooms"], test_pred)),
    }
    log(f"  test RMSE={metrics['rmse']:.2f} MAE={metrics['mae']:.2f} R2={metrics['r2']:.4f}")

    # Effective capacity per hotel. The dataset never states how many rooms
    # each hotel has, so the 99th percentile of observed occupancy is used as a
    # stand-in. The Django app needs it to turn "171 rooms occupied at the
    # City Hotel" into an occupancy *rate* it can apply to its own 50 rooms.
    capacity = (
        featured.groupby("hotel")["occupied_rooms"].quantile(0.99).round().astype(int)
    )
    log(f"  effective capacity: {capacity.to_dict()}")

    joblib.dump(
        {
            "pipeline": pipeline,
            "model_name": "Random Forest Regressor",
            "feature_columns": feature_cols,
            "metrics": metrics,
            "capacity": {str(k): int(v) for k, v in capacity.items()},
            # The engineered series travels with the model so the app can look
            # up the lag/rolling values for the equivalent date in a previous
            # season when forecasting dates beyond the dataset.
            "reference_series": featured,
            "train_cutoff": str(cutoff.date()),
            "trained_at": pd.Timestamp.now().isoformat(),
        },
        OCCUPANCY_MODEL_PATH,
        compress=COMPRESS,
    )
    log(f"  saved -> {OCCUPANCY_MODEL_PATH.name}")

    return {
        "metrics": metrics,
        "capacity": {str(k): int(v) for k, v in capacity.items()},
        "n_train_days": int(len(train)),
        "n_test_days": int(len(test)),
        "train_cutoff": str(cutoff.date()),
    }


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", default=None, help="path to hotel_bookings.csv")
    parser.add_argument(
        "--quick",
        action="store_true",
        help="skip the slowest models and shrink the grids",
    )
    args = parser.parse_args()

    started = time.time()
    csv_path = Path(args.csv) if args.csv else core.find_csv()
    log(f"reading {csv_path}")
    raw = core.load_raw(csv_path)
    log(f"  {len(raw):,} raw rows")

    modelling_df, report = core.clean(raw, drop_duplicates=True)
    log(f"  {report['rows_out']:,} rows after cleaning (dropped {report['rows_in'] - report['rows_out']:,})")

    cancellation = train_cancellation(modelling_df, quick=args.quick)
    adr = train_adr(modelling_df, quick=args.quick)
    occupancy = train_occupancy(raw)

    core.save_metadata(
        {
            "trained_at": pd.Timestamp.now().isoformat(),
            "csv_path": str(csv_path),
            "random_state": core.RANDOM_STATE,
            "cleaning_report": report,
            "cancellation": cancellation,
            "adr": adr,
            "occupancy": occupancy,
            "staffing_rules": {
                "rooms_per_housekeeper": core.ROOMS_PER_HOUSEKEEPER,
                "front_desk_bands": core.FRONT_DESK_BANDS,
                "rooms_per_maintenance": core.ROOMS_PER_MAINTENANCE,
            },
            "risk_thresholds": {
                "medium": core.RISK_MEDIUM_THRESHOLD,
                "high": core.RISK_HIGH_THRESHOLD,
            },
        }
    )
    log(f"wrote {core.METADATA_PATH.name}")
    log(f"done in {time.time() - started:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
