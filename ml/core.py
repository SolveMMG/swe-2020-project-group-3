"""
Shared data-preparation and model-building code for the Hotel & Accommodation
Management System.

Both the analysis notebook (``ml/hotel_ml_analysis.ipynb``) and the retraining
script (``ml/train.py``) import from this module.  Keeping the logic in one
place means the numbers reported in the notebook describe exactly the same
pipelines that get saved to ``ml/models/*.joblib`` and loaded by the Django app.

Nothing in here imports Django, so it can be used from a plain Python session.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import (
    GradientBoostingClassifier,
    GradientBoostingRegressor,
    RandomForestClassifier,
    RandomForestRegressor,
)
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import GaussianNB
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier, DecisionTreeRegressor

# --------------------------------------------------------------------------
# Reproducibility
# --------------------------------------------------------------------------
# One seed, used for every split and every model that has a random component,
# so that re-running the notebook gives identical numbers every time.
RANDOM_STATE = 42

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
ML_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = ML_DIR.parent
MODEL_DIR = ML_DIR / "models"
FIGURE_DIR = ML_DIR / "figures"

#: The raw Kaggle CSV is looked for in these places, in order.
CSV_CANDIDATES = (
    PROJECT_ROOT / "archive" / "hotel_bookings.csv",
    PROJECT_ROOT / "data" / "hotel_bookings.csv",
)


def find_csv() -> Path:
    """Return the path to the raw Kaggle CSV, or raise a helpful error."""
    for candidate in CSV_CANDIDATES:
        if candidate.exists():
            return candidate
    searched = "\n  ".join(str(p) for p in CSV_CANDIDATES)
    raise FileNotFoundError(
        "Could not find hotel_bookings.csv. Looked in:\n  " + searched
    )


# --------------------------------------------------------------------------
# Column groups
# --------------------------------------------------------------------------
# These two columns are recorded *after* the booking has played out:
# `reservation_status` literally says "Canceled" / "Check-Out" / "No-Show" and
# `reservation_status_date` is the date that status was set.  Training on them
# would give a near-perfect score that collapses in production, because at the
# moment we want a prediction neither value exists yet.  See the notebook for
# the demonstration.
LEAKY_COLUMNS = ["reservation_status", "reservation_status_date"]

#: Assigned at check-in rather than at booking time, so also unusable as an
#: input for a booking-time prediction.
POST_BOOKING_COLUMNS = ["assigned_room_type"]

#: Numeric inputs available the moment a booking is taken.
CANCEL_NUMERIC = [
    "lead_time",
    "arrival_date_year",
    "arrival_date_week_number",
    "arrival_date_day_of_month",
    "stays_in_weekend_nights",
    "stays_in_week_nights",
    "adults",
    "children",
    "babies",
    "is_repeated_guest",
    "previous_cancellations",
    "previous_bookings_not_canceled",
    "booking_changes",
    "days_in_waiting_list",
    "adr",
    "required_car_parking_spaces",
    "total_of_special_requests",
    "total_guests",
    "total_nights",
    "has_agent",
    "has_company",
]

#: Categorical inputs available the moment a booking is taken.
CANCEL_CATEGORICAL = [
    "hotel",
    "arrival_date_month",
    "meal",
    "country",
    "market_segment",
    "distribution_channel",
    "reserved_room_type",
    "deposit_type",
    "customer_type",
]

#: Revenue model predicts `adr`, so `adr` itself cannot be an input.
ADR_NUMERIC = [c for c in CANCEL_NUMERIC if c != "adr"]
ADR_CATEGORICAL = list(CANCEL_CATEGORICAL)

#: Bookings above this nightly rate are treated as data-entry errors, not
#: luxury suites. The dataset median is ~95 and exactly one row sits at 5400.
ADR_UPPER_LIMIT = 1000.0

MONTH_TO_NUMBER = {
    "January": 1,
    "February": 2,
    "March": 3,
    "April": 4,
    "May": 5,
    "June": 6,
    "July": 7,
    "August": 8,
    "September": 9,
    "October": 10,
    "November": 11,
    "December": 12,
}
NUMBER_TO_MONTH = {v: k for k, v in MONTH_TO_NUMBER.items()}
MONTH_ORDER = list(MONTH_TO_NUMBER)


# --------------------------------------------------------------------------
# Loading, feature engineering, cleaning
# --------------------------------------------------------------------------
def load_raw(csv_path: str | Path | None = None) -> pd.DataFrame:
    """Read the Kaggle CSV exactly as it is on disk, with no changes."""
    path = Path(csv_path) if csv_path else find_csv()
    return pd.read_csv(path)


def add_engineered_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Add the derived columns the models use. Returns a new DataFrame."""
    out = df.copy()

    # Total party size and total length of stay: the raw file splits both of
    # these across several columns, and the totals are what actually drive
    # revenue and occupancy.
    out["total_guests"] = (
        out["adults"].fillna(0) + out["children"].fillna(0) + out["babies"].fillna(0)
    )
    out["total_nights"] = out["stays_in_weekend_nights"] + out["stays_in_week_nights"]

    # `agent` and `company` are opaque ID numbers with hundreds of values and a
    # lot of missingness. Whether a booking came through *any* agent or *any*
    # company is the part that carries signal, so collapse them to flags.
    out["has_agent"] = out["agent"].notna().astype(int)
    out["has_company"] = out["company"].notna().astype(int)

    # A real calendar date for the arrival, needed for the occupancy time series.
    month_number = out["arrival_date_month"].map(MONTH_TO_NUMBER)
    out["arrival_date"] = pd.to_datetime(
        {
            "year": out["arrival_date_year"],
            "month": month_number,
            "day": out["arrival_date_day_of_month"],
        },
        errors="coerce",
    )
    return out


def clean(df: pd.DataFrame, drop_duplicates: bool = True) -> tuple[pd.DataFrame, dict]:
    """
    Clean the bookings table and report what was changed.

    Returns ``(cleaned_dataframe, report)`` where *report* records how many rows
    each rule removed, so the notebook can print an auditable summary instead of
    silently shrinking the data.

    Set ``drop_duplicates=False`` when building the occupancy time series: two
    identical rows there are two rooms that were genuinely sold, and removing
    them would understate how full the hotel was.
    """
    report: dict[str, int | float] = {"rows_in": int(len(df))}
    out = add_engineered_columns(df)

    # --- Missing values -------------------------------------------------
    # `children` is missing for 4 rows: fill with 0, the overwhelming mode.
    report["children_filled"] = int(out["children"].isna().sum())
    out["children"] = out["children"].fillna(0)

    # `country` is missing for ~0.4% of rows. It is a real category ("we do not
    # know"), so label it rather than dropping the booking.
    report["country_filled"] = int(out["country"].isna().sum())
    out["country"] = out["country"].fillna("Unknown")

    # `agent` / `company` missing means "no agent" / "no company", which the
    # has_agent / has_company flags already capture. Fill the IDs with 0 so the
    # columns are numerically clean if anything downstream looks at them.
    report["agent_filled"] = int(out["agent"].isna().sum())
    report["company_filled"] = int(out["company"].isna().sum())
    out["agent"] = out["agent"].fillna(0)
    out["company"] = out["company"].fillna(0)

    # Recompute totals now that `children` has no gaps.
    out["total_guests"] = out["adults"] + out["children"] + out["babies"]

    # --- Impossible / unusable rows -------------------------------------
    before = len(out)
    out = out[out["total_guests"] > 0]
    report["dropped_zero_guests"] = before - len(out)

    before = len(out)
    out = out[out["total_nights"] > 0]
    report["dropped_zero_nights"] = before - len(out)

    before = len(out)
    out = out[out["adr"] >= 0]
    report["dropped_negative_adr"] = before - len(out)

    # One booking has adr = 5400 against a median of ~95. That is a data-entry
    # error, not a luxury suite, and it would dominate a squared-error loss.
    before = len(out)
    out = out[out["adr"] <= ADR_UPPER_LIMIT]
    report["dropped_extreme_adr"] = before - len(out)

    before = len(out)
    out = out[out["arrival_date"].notna()]
    report["dropped_bad_arrival_date"] = before - len(out)

    # --- Duplicates -----------------------------------------------------
    if drop_duplicates:
        before = len(out)
        out = out.drop_duplicates()
        report["dropped_duplicates"] = before - len(out)
    else:
        report["dropped_duplicates"] = 0

    out = out.reset_index(drop=True)
    report["rows_out"] = int(len(out))
    return out, report


# --------------------------------------------------------------------------
# Preprocessing
# --------------------------------------------------------------------------
def build_preprocessor(
    numeric: list[str],
    categorical: list[str],
    scale: bool = False,
    dense: bool = False,
) -> ColumnTransformer:
    """
    Build the ColumnTransformer that turns a raw booking row into a feature
    matrix.

    Putting this inside a :class:`~sklearn.pipeline.Pipeline` is what lets the
    Django app hand the model a plain dict of booking fields: imputation,
    one-hot encoding and (optionally) scaling all travel with the model, so the
    app cannot accidentally encode a category differently from training.

    ``scale=True`` is for Logistic Regression and KNN, which need comparable
    feature magnitudes. Trees do not, so they skip it.

    ``dense=True`` forces a dense matrix out of the one-hot encoder. Most
    estimators accept the sparse matrix and are faster for it, but GaussianNB
    rejects sparse input outright, so it needs this.
    """
    numeric_steps: list[tuple[str, object]] = [
        ("impute", SimpleImputer(strategy="median"))
    ]
    if scale:
        numeric_steps.append(("scale", StandardScaler()))

    return ColumnTransformer(
        transformers=[
            ("num", Pipeline(numeric_steps), numeric),
            (
                "cat",
                Pipeline(
                    [
                        ("impute", SimpleImputer(strategy="most_frequent")),
                        # handle_unknown="ignore" matters in production: a guest
                        # from a country that never appeared in training must
                        # not crash the prediction.
                        (
                            "onehot",
                            OneHotEncoder(
                                handle_unknown="ignore",
                                min_frequency=20,
                                sparse_output=not dense,
                            ),
                        ),
                    ]
                ),
                categorical,
            ),
        ],
        remainder="drop",
    )


def feature_names(fitted_pipeline: Pipeline) -> list[str]:
    """Readable feature names out of a fitted pipeline, for importance plots."""
    pre = fitted_pipeline.named_steps["preprocessor"]
    return [str(n) for n in pre.get_feature_names_out()]


# --------------------------------------------------------------------------
# Model zoo
# --------------------------------------------------------------------------
def build_classifiers() -> dict[str, Pipeline]:
    """
    The candidate cancellation models, each wrapped in its own full pipeline.

    Logistic Regression is the interpretable linear baseline; the single
    Decision Tree shows what one unconstrained tree does; Random Forest and
    Gradient Boosting are the two ensemble methods we expect to win.  KNN and
    Naive Bayes are included as cheap sanity-check baselines.
    """
    scaled = lambda: build_preprocessor(CANCEL_NUMERIC, CANCEL_CATEGORICAL, scale=True)
    plain = lambda: build_preprocessor(CANCEL_NUMERIC, CANCEL_CATEGORICAL, scale=False)

    return {
        "Logistic Regression": Pipeline(
            [
                ("preprocessor", scaled()),
                (
                    "model",
                    LogisticRegression(
                        max_iter=2000,
                        random_state=RANDOM_STATE,
                        class_weight="balanced",
                    ),
                ),
            ]
        ),
        "Decision Tree": Pipeline(
            [
                ("preprocessor", plain()),
                (
                    "model",
                    DecisionTreeClassifier(
                        max_depth=12,
                        min_samples_leaf=20,
                        random_state=RANDOM_STATE,
                    ),
                ),
            ]
        ),
        "Random Forest": Pipeline(
            [
                ("preprocessor", plain()),
                (
                    "model",
                    RandomForestClassifier(
                        n_estimators=300,
                        min_samples_leaf=2,
                        n_jobs=-1,
                        random_state=RANDOM_STATE,
                    ),
                ),
            ]
        ),
        "Gradient Boosting": Pipeline(
            [
                ("preprocessor", plain()),
                (
                    "model",
                    GradientBoostingClassifier(random_state=RANDOM_STATE),
                ),
            ]
        ),
        "KNN (baseline)": Pipeline(
            [
                ("preprocessor", scaled()),
                ("model", KNeighborsClassifier(n_neighbors=15, n_jobs=-1)),
            ]
        ),
        # GaussianNB cannot consume a sparse matrix, so this one pipeline asks
        # the encoder for dense output.
        "Naive Bayes (baseline)": Pipeline(
            [
                (
                    "preprocessor",
                    build_preprocessor(
                        CANCEL_NUMERIC, CANCEL_CATEGORICAL, scale=True, dense=True
                    ),
                ),
                ("model", GaussianNB()),
            ]
        ),
    }


def build_adr_regressors() -> dict[str, Pipeline]:
    """Candidate models for predicting the average daily rate."""
    plain = lambda: build_preprocessor(ADR_NUMERIC, ADR_CATEGORICAL, scale=False)
    return {
        "Decision Tree": Pipeline(
            [
                ("preprocessor", plain()),
                (
                    "model",
                    DecisionTreeRegressor(
                        max_depth=14, min_samples_leaf=20, random_state=RANDOM_STATE
                    ),
                ),
            ]
        ),
        "Random Forest": Pipeline(
            [
                ("preprocessor", plain()),
                (
                    "model",
                    RandomForestRegressor(
                        n_estimators=300,
                        min_samples_leaf=2,
                        n_jobs=-1,
                        random_state=RANDOM_STATE,
                    ),
                ),
            ]
        ),
        "Gradient Boosting": Pipeline(
            [
                ("preprocessor", plain()),
                ("model", GradientBoostingRegressor(random_state=RANDOM_STATE)),
            ]
        ),
    }


# --------------------------------------------------------------------------
# Occupancy forecasting
# --------------------------------------------------------------------------
#: Lags and rolling windows used as occupancy features, in days.
OCCUPANCY_LAGS = (1, 2, 3, 7, 14)
OCCUPANCY_ROLLING_WINDOWS = (7, 14, 28)

OCCUPANCY_CALENDAR_FEATURES = [
    "day_of_week",
    "month",
    "week_of_year",
    "day_of_year",
    "is_weekend",
    "is_holiday",
]
OCCUPANCY_NUMERIC_FEATURES = (
    OCCUPANCY_CALENDAR_FEATURES
    + [f"lag_{lag}" for lag in OCCUPANCY_LAGS]
    + [f"roll_mean_{w}" for w in OCCUPANCY_ROLLING_WINDOWS]
)
OCCUPANCY_CATEGORICAL_FEATURES = ["hotel"]


def build_occupancy_series(df: pd.DataFrame) -> pd.DataFrame:
    """
    Turn the bookings table into a daily occupancy time series per hotel.

    A booking is one row but occupies a room for several nights, so each
    non-cancelled booking is expanded into one record per night it covers.
    Counting those records per (hotel, date) gives occupied rooms per night --
    which is the quantity a hotel manager actually plans staff around.

    Expects a cleaned frame that still contains cancellations and duplicates
    (see :func:`clean` with ``drop_duplicates=False``).
    """
    stays = df[df["is_canceled"] == 0]
    stays = stays[["hotel", "arrival_date", "total_nights"]].dropna()

    # Repeat each booking `total_nights` times, then add 0, 1, 2 ... nights to
    # the arrival date to get the actual nights occupied.
    nights = stays["total_nights"].astype(int).to_numpy()
    expanded = stays.loc[stays.index.repeat(nights)].copy()
    offsets = np.concatenate([np.arange(n) for n in nights]) if len(nights) else np.array([])
    expanded["date"] = expanded["arrival_date"] + pd.to_timedelta(offsets, unit="D")

    daily = (
        expanded.groupby(["hotel", "date"]).size().rename("occupied_rooms").reset_index()
    )

    # Fill in any night with no bookings at all as 0 rather than a missing row,
    # otherwise the lag features would silently skip over gaps.
    frames = []
    for hotel, group in daily.groupby("hotel"):
        full_range = pd.date_range(group["date"].min(), group["date"].max(), freq="D")
        filled = (
            group.set_index("date")
            .reindex(full_range)
            .assign(hotel=hotel)
            .rename_axis("date")
            .reset_index()
        )
        filled["occupied_rooms"] = filled["occupied_rooms"].fillna(0)
        frames.append(filled)

    series = pd.concat(frames, ignore_index=True)
    return series.sort_values(["hotel", "date"]).reset_index(drop=True)


#: A night is only *fully observed* if every stay that could cover it had a
#: chance to appear in the data. The CSV only holds bookings whose arrival
#: falls inside its window, so nights in the first two weeks are missing the
#: stays that began before the file starts, and nights after the last arrival
#: date are missing every stay that would have started later. Both ends show up
#: as a fake ramp. This is how many warm-up days to discard at the start.
OCCUPANCY_WARMUP_DAYS = 14


def trim_occupancy_series(
    series: pd.DataFrame, max_arrival_date: pd.Timestamp | str
) -> pd.DataFrame:
    """
    Drop the structurally incomplete nights at both ends of the series.

    Without this the model would be trained to predict a collapse in occupancy
    every September, which is an artefact of where the CSV stops rather than
    anything the hotel actually experiences.
    """
    out = series.copy()
    out["date"] = pd.to_datetime(out["date"])
    start = out["date"].min() + pd.Timedelta(days=OCCUPANCY_WARMUP_DAYS)
    end = pd.to_datetime(max_arrival_date)
    mask = (out["date"] >= start) & (out["date"] <= end)
    return out.loc[mask].reset_index(drop=True)


def _holiday_dates(years: range | list[int]) -> set:
    """Portuguese public holidays -- the dataset's two hotels are in Portugal."""
    try:
        import holidays as holidays_lib

        return set(holidays_lib.country_holidays("PT", years=list(years)).keys())
    except Exception:
        # The holiday flag is a nice-to-have, not a hard dependency.
        return set()


def add_occupancy_features(series: pd.DataFrame) -> pd.DataFrame:
    """
    Add calendar, lag and rolling-average features to the daily series.

    Lags and rolling averages are the heart of a time-series model: how full the
    hotel was yesterday and last week is by far the best clue to how full it
    will be tomorrow.  Every rolling window is computed on the *shifted* series
    so that a row never sees its own value -- that would be leakage.
    """
    out = series.sort_values(["hotel", "date"]).copy()
    dates = pd.to_datetime(out["date"])

    out["day_of_week"] = dates.dt.dayofweek
    out["month"] = dates.dt.month
    out["week_of_year"] = dates.dt.isocalendar().week.astype(int)
    out["day_of_year"] = dates.dt.dayofyear
    out["is_weekend"] = (out["day_of_week"] >= 5).astype(int)

    years = range(int(dates.dt.year.min()), int(dates.dt.year.max()) + 1)
    holiday_set = _holiday_dates(years)
    out["is_holiday"] = dates.dt.date.isin(holiday_set).astype(int)

    grouped = out.groupby("hotel")["occupied_rooms"]
    for lag in OCCUPANCY_LAGS:
        out[f"lag_{lag}"] = grouped.shift(lag)
    for window in OCCUPANCY_ROLLING_WINDOWS:
        out[f"roll_mean_{window}"] = grouped.shift(1).rolling(window).mean()

    return out


def build_occupancy_model() -> Pipeline:
    """The occupancy forecaster: a Random Forest over calendar + lag features."""
    pre = ColumnTransformer(
        transformers=[
            (
                "num",
                SimpleImputer(strategy="median"),
                OCCUPANCY_NUMERIC_FEATURES,
            ),
            (
                "cat",
                OneHotEncoder(handle_unknown="ignore"),
                OCCUPANCY_CATEGORICAL_FEATURES,
            ),
        ],
        remainder="drop",
    )
    return Pipeline(
        [
            ("preprocessor", pre),
            (
                "model",
                RandomForestRegressor(
                    n_estimators=300,
                    min_samples_leaf=2,
                    n_jobs=-1,
                    random_state=RANDOM_STATE,
                ),
            ),
        ]
    )


# --------------------------------------------------------------------------
# Staffing rules
# --------------------------------------------------------------------------
# These ratios are the configurable part of the staffing recommendation. They
# are deliberately plain constants rather than something learned, because no
# staffing data exists in the bookings dataset -- the model supplies the
# occupancy forecast, and these rules turn it into a rota.
#
# ROOMS_PER_HOUSEKEEPER: an experienced housekeeper services roughly 15 rooms
# in a shift, which is the mid-point of the 12-18 range used across the
# industry.
ROOMS_PER_HOUSEKEEPER = 15

#: Front-desk cover by occupancy band, as (minimum occupied rooms, staff).
FRONT_DESK_BANDS: tuple[tuple[int, int], ...] = (
    (0, 1),
    (20, 2),
    (50, 3),
    (100, 4),
)

#: One maintenance technician on site, plus another for every 80 occupied rooms.
ROOMS_PER_MAINTENANCE = 80
MIN_MAINTENANCE_STAFF = 1


def recommend_staffing(occupied_rooms: float) -> dict[str, int]:
    """
    Turn a predicted occupancy for one day into a staffing recommendation.

    Rule-based on purpose: the ratios above are management policy, so they
    should be readable and adjustable without retraining anything.
    """
    rooms = max(0, int(math.ceil(occupied_rooms)))

    housekeepers = math.ceil(rooms / ROOMS_PER_HOUSEKEEPER) if rooms else 0

    front_desk = FRONT_DESK_BANDS[0][1]
    for threshold, staff in FRONT_DESK_BANDS:
        if rooms >= threshold:
            front_desk = staff

    maintenance = max(
        MIN_MAINTENANCE_STAFF, math.ceil(rooms / ROOMS_PER_MAINTENANCE)
    ) if rooms else 0

    return {
        "occupied_rooms": rooms,
        "housekeepers": housekeepers,
        "front_desk": front_desk,
        "maintenance": maintenance,
        "total_staff": housekeepers + front_desk + maintenance,
    }


# --------------------------------------------------------------------------
# Risk banding (shared with the Django app)
# --------------------------------------------------------------------------
#: Probability thresholds that turn a cancellation score into a badge colour.
RISK_MEDIUM_THRESHOLD = 0.40
RISK_HIGH_THRESHOLD = 0.70


def risk_band(probability: float) -> str:
    """Map a cancellation probability to ``"low"`` / ``"medium"`` / ``"high"``."""
    if probability >= RISK_HIGH_THRESHOLD:
        return "high"
    if probability >= RISK_MEDIUM_THRESHOLD:
        return "medium"
    return "low"


# --------------------------------------------------------------------------
# Metadata helpers
# --------------------------------------------------------------------------
METADATA_PATH = MODEL_DIR / "metadata.json"


def save_metadata(metadata: dict) -> None:
    """
    Write the training report to ``ml/models/metadata.json``.

    ``default=str`` means numpy scalars and timestamps serialise instead of
    raising, which keeps the caller from having to convert every metric by
    hand. The Django app reads this file to populate its Models page.
    """
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_PATH.write_text(json.dumps(metadata, indent=2, default=str))


def load_metadata() -> dict:
    """Read the training report back, or an empty dict before the first run."""
    if METADATA_PATH.exists():
        return json.loads(METADATA_PATH.read_text())
    return {}
