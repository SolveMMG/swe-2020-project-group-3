"""
The one place the Django app talks to the machine-learning models.

Everything else in the project imports from here, which means:

* the three ``.joblib`` files are loaded once per process and then cached;
* the mapping from a :class:`~reservations.models.Reservation` to the column
  names the models were trained on lives in exactly one function, so it cannot
  drift out of step with ``ml/core.py``;
* if the model files are missing -- a fresh clone before ``python ml/train.py``
  has been run -- every function degrades to a sensible non-ML answer instead
  of raising, so the app still works end to end.

Run ``python ml/train.py`` to produce the model files.
"""

from __future__ import annotations

import logging
import sys
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

# `ml/core.py` holds the feature definitions shared with the training script.
ML_DIR = Path(settings.BASE_DIR) / "ml"
if str(ML_DIR) not in sys.path:
    sys.path.insert(0, str(ML_DIR))

try:
    import core as ml_core

    RISK_MEDIUM_THRESHOLD = ml_core.RISK_MEDIUM_THRESHOLD
    RISK_HIGH_THRESHOLD = ml_core.RISK_HIGH_THRESHOLD
    risk_band = ml_core.risk_band
    recommend_staffing = ml_core.recommend_staffing
    CORE_AVAILABLE = True
except Exception as exc:  # pragma: no cover - only hit if ml/ is missing
    logger.warning("ml/core.py unavailable (%s); using built-in fallbacks", exc)
    ml_core = None
    CORE_AVAILABLE = False
    RISK_MEDIUM_THRESHOLD, RISK_HIGH_THRESHOLD = 0.40, 0.70

    def risk_band(probability: float) -> str:
        if probability >= RISK_HIGH_THRESHOLD:
            return "high"
        if probability >= RISK_MEDIUM_THRESHOLD:
            return "medium"
        return "low"

    def recommend_staffing(occupied_rooms: float) -> dict:
        import math

        rooms = max(0, int(math.ceil(occupied_rooms)))
        return {
            "occupied_rooms": rooms,
            "housekeepers": math.ceil(rooms / 15) if rooms else 0,
            "front_desk": 1 if rooms < 20 else 2 if rooms < 50 else 3,
            "maintenance": 1 if rooms else 0,
            "total_staff": 0,
        }


MODEL_DIR = Path(settings.ML_MODEL_DIR)
CANCELLATION_PATH = MODEL_DIR / "cancellation_model.joblib"
ADR_PATH = MODEL_DIR / "adr_model.joblib"
OCCUPANCY_PATH = MODEL_DIR / "occupancy_model.joblib"

#: Which of the dataset's two hotels this installation most resembles. The
#: models were trained on a City Hotel and a Resort Hotel; the seasonal shape
#: of the forecast comes from whichever profile is named here.
HOTEL_PROFILE = getattr(settings, "HOTEL_PROFILE", "City Hotel")

#: Month names spelled the way the dataset spells them -- the models were
#: trained on "July", not 7, so the mapping has to match exactly.
MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]

#: Fallback price scale, used only if the hotel has no room types defined yet.
DEFAULT_PRICE_SCALE = float(getattr(settings, "DEFAULT_PRICE_SCALE", 75.0))


# --------------------------------------------------------------------------
# Model loading
# --------------------------------------------------------------------------
@lru_cache(maxsize=None)
def _load(path_str: str):
    """
    Load one joblib bundle, caching it for the life of the process.

    Returns ``None`` rather than raising when the file is absent or corrupt --
    callers treat ``None`` as "no model, use the fallback".
    """
    path = Path(path_str)
    if not path.exists():
        logger.info("Model file not found: %s", path.name)
        return None
    try:
        import joblib

        bundle = joblib.load(path)
        logger.info("Loaded %s", path.name)
        return bundle
    except Exception as exc:  # pragma: no cover - corrupt file
        logger.error("Could not load %s: %s", path.name, exc)
        return None


def cancellation_bundle():
    """The cancellation model and its metadata, or None if not trained yet."""
    return _load(str(CANCELLATION_PATH))


def adr_bundle():
    """The revenue model and its metadata, or None if not trained yet."""
    return _load(str(ADR_PATH))


def occupancy_bundle():
    """The occupancy forecaster, its capacities and reference series, or None."""
    return _load(str(OCCUPANCY_PATH))


def clear_cache() -> None:
    """Forget the loaded models and the calibrated price scale."""
    _load.cache_clear()
    price_scale.cache_clear()


def models_available() -> dict[str, bool]:
    """Which models are ready. The dashboard shows a warning if any are not."""
    return {
        "cancellation": cancellation_bundle() is not None,
        "revenue": adr_bundle() is not None,
        "occupancy": occupancy_bundle() is not None,
    }


def model_metadata() -> dict:
    """Training metrics written by ``ml/train.py``, for the model-info page."""
    if CORE_AVAILABLE:
        try:
            return ml_core.load_metadata()
        except Exception:
            return {}
    return {}


# --------------------------------------------------------------------------
# Price calibration
# --------------------------------------------------------------------------
@lru_cache(maxsize=1)
def price_scale() -> float:
    """
    How many units of this hotel's currency correspond to one unit of the
    models' price scale.

    This matters more than it looks. The models learned from Portuguese hotels
    pricing in euros, where `adr` runs from roughly 0 to 400. This hotel prices
    in Kenyan shillings, where the same room is 7,000. Since `adr` is an input
    to the cancellation model and the target of the revenue model, handing over
    7,000 unchanged would put every booking far outside the range the models
    ever saw -- they would all fall down the same "extremely expensive" branch
    and the predictions would be meaningless.

    Rather than hard-code an exchange rate, the factor is *calibrated*: the
    hotel's own median room price divided by the median ADR the revenue model
    was trained on. That lines up the two price levels in real terms, not just
    nominally, so a mid-range room here maps onto a mid-range room there. The
    model then contributes what it is actually good at -- the *relative*
    differences between a suite and a single, or peak season and off-peak.
    """
    bundle = adr_bundle()
    model_median = float(bundle.get("median_adr") or 0) if bundle else 0.0
    if model_median <= 0:
        return DEFAULT_PRICE_SCALE

    try:
        from rooms.models import Room

        prices = sorted(
            float(room.room_type.base_price)
            for room in Room.objects.select_related("room_type")
        )
        if not prices:
            return DEFAULT_PRICE_SCALE
        hotel_median = prices[len(prices) // 2]
        return hotel_median / model_median
    except Exception as exc:  # pragma: no cover - database not ready
        logger.warning("Could not calibrate price scale (%s); using default", exc)
        return DEFAULT_PRICE_SCALE


def to_model_price(amount) -> float:
    """This hotel's currency -> the models' price scale."""
    scale = price_scale()
    return float(amount or 0) / scale if scale else float(amount or 0)


def to_hotel_price(amount) -> Decimal:
    """The models' price scale -> this hotel's currency."""
    return Decimal(str(round(float(amount) * price_scale(), 2)))


# --------------------------------------------------------------------------
# Turning a Reservation into model input
# --------------------------------------------------------------------------
def _count_special_requests(text: str) -> int:
    """
    The dataset stores a *count* of special requests; the app stores the text.

    One request per non-empty line, capped at 5 to stay inside the range the
    model saw during training.
    """
    if not text:
        return 0
    lines = [line for line in text.splitlines() if line.strip()]
    return min(len(lines), 5)


def reservation_features(reservation) -> dict:
    """
    Build the raw feature dict for one reservation.

    The keys are the Kaggle dataset's column names. They go straight into the
    saved scikit-learn Pipeline, which does its own imputation and one-hot
    encoding, so nothing here needs to know about encodings.
    """
    guest = reservation.guest
    check_in = reservation.check_in

    # The dataset's `agent` and `company` columns are booking-source IDs the app
    # does not keep. The models use the derived "did a trade partner book this"
    # flags instead, which the market segment tells us.
    has_agent = int(
        reservation.market_segment
        in {"Online TA", "Offline TA/TO", "Groups", "Aviation"}
    )
    has_company = int(reservation.market_segment == "Corporate")

    return {
        "hotel": HOTEL_PROFILE,
        "lead_time": reservation.lead_time,
        "arrival_date_year": check_in.year,
        "arrival_date_month": MONTH_NAMES[check_in.month - 1],
        "arrival_date_week_number": check_in.isocalendar()[1],
        "arrival_date_day_of_month": check_in.day,
        "stays_in_weekend_nights": reservation.weekend_nights,
        "stays_in_week_nights": reservation.week_nights,
        "adults": reservation.adults,
        "children": reservation.children,
        "babies": reservation.babies,
        "meal": reservation.meal,
        "country": (guest.nationality or "Unknown").upper(),
        "market_segment": reservation.market_segment,
        "distribution_channel": reservation.distribution_channel,
        "is_repeated_guest": int(guest.is_repeated_guest),
        "previous_cancellations": guest.previous_cancellations,
        "previous_bookings_not_canceled": guest.previous_stays,
        "reserved_room_type": reservation.room_type.code,
        "booking_changes": reservation.booking_changes,
        "deposit_type": reservation.deposit_type,
        "days_in_waiting_list": reservation.days_in_waiting_list,
        "customer_type": reservation.customer_type,
        # Converted onto the models' price scale -- see price_scale().
        "adr": to_model_price(reservation.rate_per_night),
        "required_car_parking_spaces": reservation.required_car_parking_spaces,
        "total_of_special_requests": _count_special_requests(
            reservation.special_requests
        ),
        "total_guests": reservation.total_guests,
        "total_nights": reservation.nights,
        "has_agent": has_agent,
        "has_company": has_company,
    }


# --------------------------------------------------------------------------
# 1. Cancellation risk
# --------------------------------------------------------------------------
def predict_cancellation_risk(reservation) -> float | None:
    """
    Probability (0-1) that this booking will be cancelled.

    Returns ``None`` when the model is unavailable, so callers can tell
    "no prediction" apart from "predicted zero risk".
    """
    bundle = cancellation_bundle()
    if bundle is None:
        return None
    try:
        import pandas as pd

        row = pd.DataFrame([reservation_features(reservation)])
        return float(bundle["pipeline"].predict_proba(row)[0, 1])
    except Exception as exc:
        logger.error("Cancellation prediction failed for %s: %s", reservation, exc)
        return None


# --------------------------------------------------------------------------
# 2. Revenue estimation
# --------------------------------------------------------------------------
def predict_adr(reservation) -> Decimal | None:
    """Model-estimated average daily rate for this booking."""
    bundle = adr_bundle()
    if bundle is None:
        return None
    try:
        import pandas as pd

        features = reservation_features(reservation)
        features.pop("adr", None)  # the target -- must not be an input
        row = pd.DataFrame([features])
        value = float(bundle["pipeline"].predict(row)[0])
        # The model predicts on its own price scale; convert back.
        return to_hotel_price(max(value, 0.0))
    except Exception as exc:
        logger.error("ADR prediction failed for %s: %s", reservation, exc)
        return None


def score_reservation(reservation, save: bool = True) -> dict:
    """
    Run both booking-level models and store the results on the reservation.

    Called from the reservation create/edit views so that every booking in the
    system carries an up-to-date risk score and revenue estimate.
    """
    from django.utils import timezone

    risk = predict_cancellation_risk(reservation)
    adr = predict_adr(reservation)

    reservation.cancellation_risk = risk
    reservation.predicted_adr = adr
    reservation.risk_scored_at = timezone.now() if risk is not None else None

    if save and reservation.pk:
        reservation.save(
            update_fields=["cancellation_risk", "predicted_adr", "risk_scored_at"]
        )

    return {
        "cancellation_risk": risk,
        "risk_band": risk_band(risk) if risk is not None else None,
        "predicted_adr": adr,
        "estimated_revenue": (adr * reservation.nights) if adr is not None else None,
    }


def expected_revenue(reservations) -> Decimal:
    """
    Risk-adjusted revenue across a set of reservations.

    Each booking contributes ``rate x nights x (1 - cancellation risk)``, so a
    booking the model thinks is 80% likely to fall through only counts for a
    fifth of its face value. Bookings with no score count in full.
    """
    total = Decimal("0")
    for reservation in reservations:
        value = reservation.predicted_adr or reservation.rate_per_night or Decimal("0")
        gross = Decimal(value) * reservation.nights
        risk = reservation.cancellation_risk
        factor = Decimal(str(1 - risk)) if risk is not None else Decimal("1")
        total += gross * factor
    return total.quantize(Decimal("0.01"))


# --------------------------------------------------------------------------
# 3. Occupancy forecast
# --------------------------------------------------------------------------
def _on_the_books(start: date, days: int) -> dict[date, float]:
    """
    Rooms already sold for each night, discounted by cancellation risk.

    This is the hotel's own confirmed position. A booking the model rates at
    30% cancellation risk counts as 0.7 of a room.
    """
    from reservations.models import Reservation

    end = start + timedelta(days=days)
    booked: dict[date, float] = {start + timedelta(days=i): 0.0 for i in range(days)}

    for reservation in Reservation.objects.active().overlapping(start, end):
        risk = reservation.cancellation_risk or 0.0
        weight = 1.0 - risk
        night = max(reservation.check_in, start)
        while night < min(reservation.check_out, end):
            if night in booked:
                booked[night] += weight
            night += timedelta(days=1)
    return booked


def _seasonal_forecast(start: date, days: int, room_count: int) -> dict[date, float]:
    """
    Seasonal occupancy predicted by the trained Random Forest.

    The model learned from two Portuguese hotels of 180-225 rooms, while this
    installation has its own, different room count. So the prediction is
    converted into an occupancy *rate* (predicted rooms / that hotel's
    effective capacity) and then applied to our room count.

    The model also needs lag and rolling-average features, which do not exist
    for a date in the future. They are taken from the equivalent calendar date
    in the most recent season the model was trained on -- the same
    year-on-year comparison a revenue manager would make by hand.
    """
    bundle = occupancy_bundle()
    if bundle is None or room_count <= 0:
        return {}

    try:
        import pandas as pd

        reference = bundle["reference_series"]
        reference = reference[reference["hotel"] == HOTEL_PROFILE].copy()
        if reference.empty:
            return {}

        reference["date"] = pd.to_datetime(reference["date"])
        capacity = float(bundle["capacity"].get(HOTEL_PROFILE, 0)) or float(
            reference["occupied_rooms"].max()
        )
        if capacity <= 0:
            return {}

        # Index the reference season by day-of-year so any future date can find
        # its seasonal counterpart.
        reference["doy"] = reference["date"].dt.dayofyear
        by_doy = reference.groupby("doy").last()

        lag_cols = [c for c in reference.columns if c.startswith(("lag_", "roll_mean_"))]
        rows = []
        targets = [start + timedelta(days=i) for i in range(days)]

        for target in targets:
            doy = target.timetuple().tm_yday
            # Nearest day-of-year we have reference data for.
            nearest = min(by_doy.index, key=lambda d: min(abs(d - doy), 365 - abs(d - doy)))
            source = by_doy.loc[nearest]

            row = {
                "hotel": HOTEL_PROFILE,
                # Calendar features come from the real target date, so the
                # day-of-week pattern is correct for the year we are in.
                "day_of_week": target.weekday(),
                "month": target.month,
                "week_of_year": target.isocalendar()[1],
                "day_of_year": doy,
                "is_weekend": int(target.weekday() >= 5),
                "is_holiday": int(source.get("is_holiday", 0)),
            }
            for col in lag_cols:
                row[col] = float(source[col]) if pd.notna(source[col]) else None
            rows.append(row)

        frame = pd.DataFrame(rows)[bundle["feature_columns"]]
        predictions = bundle["pipeline"].predict(frame)

        result = {}
        for target, predicted_rooms in zip(targets, predictions):
            rate = min(max(float(predicted_rooms) / capacity, 0.0), 1.0)
            result[target] = rate * room_count
        return result
    except Exception as exc:
        logger.error("Occupancy forecast failed: %s", exc)
        return {}


def forecast_occupancy(days: int = 30, start: date | None = None) -> list[dict]:
    """
    Forecast occupancy and staffing for the next *days* nights.

    Each entry combines two sources:

    * **confirmed** -- rooms already sold for that night, discounted by each
      booking's cancellation risk;
    * **seasonal** -- what the occupancy model expects for that date.

    The forecast is the larger of the two, capped at the number of rooms the
    hotel actually has. Rooms already sold are a floor the hotel cannot drop
    below, while the seasonal model supplies the walk-ins and late bookings
    that have not arrived yet.
    """
    from rooms.models import Room

    start = start or date.today()
    room_count = Room.objects.exclude(status=Room.Status.MAINTENANCE).count()

    confirmed = _on_the_books(start, days)
    seasonal = _seasonal_forecast(start, days, room_count)

    rows = []
    for index in range(days):
        day = start + timedelta(days=index)
        on_books = confirmed.get(day, 0.0)
        expected = seasonal.get(day)

        if expected is None:
            predicted = on_books
            source = "confirmed bookings only"
        else:
            predicted = max(on_books, expected)
            source = "model" if expected >= on_books else "confirmed bookings"

        predicted = min(predicted, room_count) if room_count else predicted
        occupancy_rate = (predicted / room_count * 100) if room_count else 0.0

        rows.append(
            {
                "date": day,
                "confirmed_rooms": round(on_books, 1),
                "seasonal_rooms": round(expected, 1) if expected is not None else None,
                "predicted_rooms": round(predicted, 1),
                "occupancy_rate": round(occupancy_rate, 1),
                "source": source,
                "staffing": recommend_staffing(predicted),
            }
        )
    return rows


def staffing_plan(days: int = 7, start: date | None = None) -> list[dict]:
    """Just the staffing side of the forecast, for the rota table."""
    return [
        {"date": row["date"], "predicted_rooms": row["predicted_rooms"], **row["staffing"]}
        for row in forecast_occupancy(days=days, start=start)
    ]
