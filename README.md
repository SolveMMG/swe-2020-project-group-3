# Hotel & Accommodation Management System

A hotel management system with machine learning built in: it predicts which bookings
will be cancelled, estimates the revenue a booking will bring, forecasts occupancy for
the coming month and turns that forecast into a staffing rota.

Built for the **Machine Learning and Big Data** course. Django + SQLite for the
application, scikit-learn for the models.

---

## Contents

- [What it does](#what-it-does)
- [Setup](#setup)
- [Demo logins](#demo-logins)
- [Project structure](#project-structure)
- [The machine learning](#the-machine-learning)
- [Retraining the models](#retraining-the-models)
- [Running the tests](#running-the-tests)
- [Notes and limitations](#notes-and-limitations)

---

## What it does

### The hotel system

| Module | What it covers |
|---|---|
| **Accounts** | Three roles — Manager, Receptionist, Housekeeping — as Django auth groups, with every page access-controlled |
| **Rooms** | Room types (price, capacity) and individual rooms with status: available, occupied, cleaning, maintenance |
| **Guests** | Registration with ID/passport, contact details, nationality, and full booking history |
| **Reservations** | Create, edit and cancel bookings with overlap-proof availability checking |
| **Check-in / out** | Check-in assigns a room; check-out bills the stay and sends the room for cleaning |
| **Housekeeping** | Tasks raised automatically at check-out; marking one done releases the room |
| **Billing** | Invoice per stay (room nights, meals, parking, extras), payments by cash / card / M-Pesa / bank, outstanding balances, printable invoice |

### The machine learning

| Feature | Where you see it |
|---|---|
| **Cancellation risk** | A coloured badge on every reservation list and detail page, plus a follow-up worklist of upcoming bookings the model is uneasy about |
| **Revenue estimate** | Predicted rate × nights on each booking, and risk-adjusted expected revenue for the next 30 days |
| **Occupancy forecast** | A 30-day chart on the dashboard and a full forecast page |
| **Staffing plan** | A day-by-day table of housekeepers, front desk and maintenance derived from the forecast |

---

## Setup

Python 3.10 or newer.

```bash
# 1. Clone and enter the project
cd swe-2020-project-group-3

# 2. Create a virtual environment
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Set up the database
python manage.py migrate

# 5. Download the dataset to archive/hotel_bookings.csv  (see below), then
#    train the models  (~15-25 minutes; see "Retraining" below)
python ml/train.py

# 6. Load demo data  (prints the login details)
python manage.py seed_data

# 7. Run it
python manage.py runserver
```

Then open <http://127.0.0.1:8000/> and sign in.

### The dataset

The models train on the Kaggle **Hotel Booking Demand** dataset — 119,390 bookings from
a City Hotel and a Resort Hotel in Portugal, July 2015 to August 2017.

**It is not in this repository.** At 16 MB it does not belong in git, so it is
gitignored. Download it before step 5 above:

1. Get it from Kaggle: <https://www.kaggle.com/datasets/jessemostipak/hotel-booking-demand>
2. Save it as `archive/hotel_bookings.csv`

`ml/core.py` looks in `archive/` first and then `data/`, so either location works. If
neither has it, `python ml/train.py` fails immediately with a message naming both paths
rather than failing halfway through.

> **This dataset is only used to train the models.** The hotel's own records — rooms,
> guests, bookings, invoices — are created by `python manage.py seed_data` and are
> entirely separate.

### Running the app before training

The app works without the model files. `analytics/ml_service.py` detects that they are
missing and falls back gracefully: risk badges show "n/a", and the occupancy forecast
uses confirmed bookings only. A banner on the affected pages explains what is missing.
Nothing crashes.

---

## Demo logins

`python manage.py seed_data` creates these. Password for all of them: **`hotel1234`**

| Username | Role | Can see |
|---|---|---|
| `manager` | Admin / Manager | Everything — dashboard, revenue, staff admin, room types, model metrics |
| `reception` | Receptionist | Front desk, reservations, guests, check-in/out, billing, rooms |
| `reception2` | Receptionist | As above |
| `housekeeping` | Housekeeping | The cleaning queue, room status, dashboard |
| `housekeeping2` | Housekeeping | As above |

To create a Django admin superuser as well:

```bash
python manage.py createsuperuser
```

### What the seed data contains

~50 rooms across 6 types, 300 guests, and roughly 550 reservations spread across past
stays, current in-house guests, today's arrivals and departures, and 90 days of future
bookings — so every page and chart has realistic data. Around 260 invoices are raised
with a mix of paid, part-paid and unpaid balances.

---

## Project structure

```
swe-2020-project-group-3/
├── archive/
│   └── hotel_bookings.csv          Kaggle training dataset
│
├── ml/                             Machine learning (no Django imports)
│   ├── core.py                     Shared: cleaning rules, feature lists, model builders
│   ├── train.py                    Headless retraining script
│   ├── hotel_ml_analysis.ipynb     The full analysis, explained step by step
│   ├── hotel_ml_analysis.pdf       Exported notebook
│   ├── models/                     Saved pipelines (*.joblib) + metadata.json
│   └── figures/                    Plots exported by the notebook
│
├── config/                         Django settings, root URLs
│
├── accounts/                       Roles, permissions, login, staff admin
│   └── management/commands/
│       └── seed_data.py            Demo data generator
├── rooms/                          Room types and rooms
├── guests/                         Guest registration and history
├── reservations/                   Bookings, availability, check-in / check-out
├── housekeeping/                   Cleaning task queue
├── billing/                        Invoices, line items, payments
│   └── services.py                 Invoice construction
├── analytics/                      Dashboard and ML pages
│   └── ml_service.py               ← the only place Django talks to the models
│
├── templates/                      Bootstrap 5 templates
├── static/css/app.css              Sidebar layout and components
├── manage.py
└── requirements.txt
```

### Two design decisions worth knowing

**`ml/core.py` is shared between the notebook and the app.** Cleaning rules, feature
lists and model definitions live in one place, so the numbers reported in the notebook
describe exactly the pipelines that get saved and loaded. They cannot drift apart.

**`analytics/ml_service.py` is the only bridge.** Nothing else in the Django code
imports a model. That module loads each `.joblib` once per process, caches it, maps a
`Reservation` onto the column names the models expect, and returns `None` instead of
raising if a model file is absent.

---

## The machine learning

Full working, with explanations and plots at every step, is in
**`ml/hotel_ml_analysis.ipynb`** (also exported as `ml/hotel_ml_analysis.pdf`).

### Results

All figures are on a held-out test set, with the leaky columns removed. Training scores
are shown alongside test scores so the overfitting gap is visible.

| Task | Model chosen | Test result | Training score |
|---|---|---|---|
| **Cancellation** | Random Forest (tuned) | **ROC-AUC 0.901**, accuracy 0.835, precision 0.769, recall 0.576, F1 0.659 | accuracy 0.924 |
| **Revenue (ADR)** | Random Forest | **R² 0.868**, RMSE 18.38, MAE 11.17 | R² 0.961 |
| **Occupancy** | Random Forest, time-based split | **RMSE 7.16 rooms**, MAE 5.09, R² 0.880 | RMSE 10.26, R² 0.961 |
| **Staffing** | Rule-based ratios | 1 housekeeper per 15 occupied rooms | — |

#### All models compared — cancellation

Selected on ROC-AUC. Ranked best to worst:

| Model | Train acc. | Test acc. | Precision | Recall | F1 | ROC-AUC |
|---|---|---|---|---|---|---|
| **Random Forest** | 0.9233 | 0.8358 | 0.7707 | 0.5789 | 0.6612 | **0.9013** |
| Gradient Boosting | 0.8178 | 0.8168 | 0.7255 | 0.5439 | 0.6217 | 0.8732 |
| Decision Tree | 0.8279 | 0.8203 | 0.6974 | 0.6198 | 0.6563 | 0.8727 |
| KNN (baseline) | 0.8269 | 0.7999 | 0.6834 | 0.5166 | 0.5884 | 0.8375 |
| Logistic Regression | 0.7502 | 0.7460 | 0.5283 | 0.7690 | 0.6263 | 0.8340 |
| Naive Bayes (baseline) | 0.7346 | 0.7314 | 0.5382 | 0.2099 | 0.3020 | 0.7308 |

Tuned with `GridSearchCV` (3-fold, ROC-AUC, training set only) over `n_estimators`,
`max_depth` and `min_samples_leaf`. Best: `n_estimators=500, max_depth=None,
min_samples_leaf=2`, cross-validated AUC 0.898. Tuning moved the test AUC from 0.9013 to
0.9014 — the honest outcome for a Random Forest, whose defaults are already strong.

Two things to read in that table. **Logistic Regression has the best recall (0.769) and
the worst precision (0.528)** — `class_weight="balanced"` makes it flag far more bookings,
catching more real cancellations at the cost of false alarms. **Naive Bayes is worst**, as
expected: it assumes features are independent, and lead time, deposit type and market
segment are clearly entangled.

#### All models compared — revenue

| Model | Train R² | Test R² | RMSE | MAE |
|---|---|---|---|---|
| **Random Forest** | 0.9614 | **0.8680** | 18.38 | 11.17 |
| Decision Tree | 0.8047 | 0.7769 | 23.89 | 15.59 |
| Gradient Boosting | 0.7560 | 0.7515 | 25.22 | 17.84 |

#### Model size vs accuracy

Worth knowing before you run `ml/train.py`: selecting purely on ROC-AUC makes
`GridSearchCV` pick the largest forest on offer, and an unconstrained 500-tree Random
Forest on 69,000 rows is **497 MB** uncompressed. The models are saved with
`compress=3`, which cuts that about fivefold and changes no prediction.

Constraining the trees shrinks it much further for very little accuracy:

| Configuration | ROC-AUC | Accuracy | File (compressed) | Load time |
|---|---|---|---|---|
| **500 trees, unlimited depth, leaf 2** (what we ship) | **0.9014** | 0.8348 | 100 MB | 2.7 s |
| 300 trees, unlimited depth, leaf 5 | 0.8949 | 0.8292 | 31 MB | 0.7 s |
| 300 trees, depth 24, leaf 10 | 0.8876 | 0.8241 | 17 MB | 0.4 s |
| 250 trees, depth 20, leaf 20 | 0.8813 | 0.8174 | 8.7 MB | 0.2 s |

We kept the accuracy-optimal model, so the three files total ~237 MB. They are
gitignored, and `ml_service.py` loads each once per process, so the cost is a one-off
~5 s on the first prediction and ~0.12 s after that. If you need smaller files, pass
tighter bounds in the `grids` dict in `ml/train.py` — losing 0.007 AUC buys a 20×
reduction, which is the better trade for anything that has to be deployed.

#### Data used

119,390 raw rows → **86,637 after cleaning**. Removed: 31,926 exact duplicates, 645
zero-night bookings, 180 with no guests, 1 negative rate, 1 rate above 1,000. Filled: 488
missing countries, 4 missing child counts, and the agent/company IDs.

Deduplication moves the cancellation rate from 37.0% to 27.7%, so the predicted
probabilities are calibrated to the deduplicated population.

### 1. Cancellation prediction — classification

Predicts `is_canceled` from information available **at the moment the booking is taken**.

Compared Logistic Regression, Decision Tree, Random Forest and Gradient Boosting, with
KNN and Naive Bayes as baselines. Selected on ROC-AUC, then tuned with `GridSearchCV`
(3-fold, on the training set only).

**The leakage problem.** Two columns had to be dropped:

- `reservation_status` — literally states `Canceled` / `Check-Out` / `No-Show`. It is the
  target written in another column.
- `reservation_status_date` — the date that status was set.
- `assigned_room_type` — a subtler case: a room is only assigned at **check-in**, so it
  exists only for bookings that were honoured.

Neither of the first two exists when a prediction is actually needed. The notebook
demonstrates this: a shallow decision tree using `reservation_status` reaches ~100%
accuracy, and the same tree without it manages ~70%. A result that looks too good is a
reason for suspicion.

**What drives the prediction:** lead time dominates, followed by deposit type, ADR and
country. The most *actionable* findings are negative predictors — **special requests and
parking reservations sharply reduce cancellation risk**, because a guest who engages with
their booking turns up.

### 2. Revenue estimation — regression

Predicts `adr` (average daily rate) for non-cancelled bookings; booking revenue is
predicted ADR × total nights. Compared Decision Tree, Random Forest and Gradient Boosting
regressors on RMSE, MAE and R².

Individual bookings are predicted within about 11 of the true rate on a mean rate near
100. Those errors are roughly symmetric, so across a portfolio they cancel out — the
predicted total for the whole test set lands within a fraction of a percent of actual.
**Use it for aggregate forecasting, not for pricing a single room.**

### 3. Occupancy forecasting — time series

Each non-cancelled booking is expanded across the nights it covers, then counted per
(hotel, date) to give occupied rooms per night.

Features: day of week, month, ISO week, day of year, weekend and Portuguese
public-holiday flags, lags at 1/2/3/7/14 days, and rolling means over 7/14/28 days. Every
rolling window is computed on the shifted series so a row never sees its own value.

**Split on time, never at random.** The model trains on everything up to a cut-off and is
tested on the final four months. A random split would let it see the future while
predicting the past.

**One more fix that matters:** the raw series shows a fake collapse every September. The
CSV only holds bookings whose *arrival* falls inside its window, so nights after the last
arrival date contain only the tails of stays already running. Those nights, and a 14-day
warm-up at the start, are trimmed before training.

### 4. Staffing recommendation — rule-based

Deliberately **not** a model: the dataset contains no staffing data, so there is nothing
to learn from. The ratios are named constants in `ml/core.py` that a manager can change
without retraining anything:

```python
ROOMS_PER_HOUSEKEEPER = 15        # housekeepers = ceil(rooms / 15)
FRONT_DESK_BANDS = ((0, 1), (20, 2), (50, 3), (100, 4))
ROOMS_PER_MAINTENANCE = 80        # plus one always on site
```

### How the app uses models trained on a different hotel

The models learned from Portuguese hotels of 180–225 rooms in 2015–2017, pricing in
euros. This app is a 50-room hotel running today and quoting Kenyan shillings. Two
separate gaps have to be bridged.

#### Price scale

`adr` is an input to the cancellation model and the target of the revenue model. In
training it ranged from roughly 0 to 400 (euros); this hotel's rooms are 4,500 to 32,000
(shillings). Passing 7,200 straight through would put every booking far outside anything
the models saw — they would all fall down the same "extremely expensive" branch and the
predictions would be meaningless.

Rather than hard-code an exchange rate, `analytics.ml_service.price_scale()` **calibrates**
the factor: this hotel's median room price divided by the median rate the revenue model
was trained on. That lines the two price levels up in real terms, so a mid-range room
here maps onto a mid-range room there, and the model contributes what it is genuinely
good at — the *relative* difference between a suite and a single, or peak and off-peak.

```
hotel median room price   KSh 7,200
model median ADR                95      ->  scale = 75.8
```

Rates are divided by the scale on the way in and multiplied by it on the way out. If
your hotel's prices and the training data share a currency, the scale comes out near 1
on its own — nothing to configure.

#### Occupancy

The forecast bridges the size and date gap in three steps:

1. **Borrow the seasonal shape** — for each future date, take lag features from the
   equivalent day-of-year in the training series, while using the *real* calendar
   features for the actual year.
2. **Convert to a rate, then rescale** — divide by the training hotel's effective
   capacity (99th percentile of observed occupancy) to get an occupancy rate, then apply
   it to this hotel's room count.
3. **Take the maximum of the model and the on-the-books position** — rooms already sold,
   each discounted by its own cancellation probability, form a floor. The seasonal model
   supplies the walk-ins still to come.

Step 3 is where the models meet: the cancellation model discounts confirmed bookings and
the occupancy model fills in the rest. The forecast page shows both lines separately.

---

## Retraining the models

```bash
python ml/train.py                 # full run, ~15-25 min
python ml/train.py --quick         # smaller grids, skips the slowest models
python ml/train.py --csv path.csv  # train from a different CSV
```

This writes:

```
ml/models/cancellation_model.joblib
ml/models/adr_model.joblib
ml/models/occupancy_model.joblib
ml/models/metadata.json
```

The notebook does the same work with narration and plots, and saves the same files.

**After retraining**, re-score the existing bookings so the badges reflect the new model:

```bash
python manage.py seed_data         # rebuilds demo data and re-scores everything
```

New and edited reservations are scored automatically on save, so this is only needed for
bookings that already existed.

Signed in as a manager, **Insights → Models** shows which models are loaded, their
metrics and when they were trained.

---

## Running the tests

```bash
python manage.py test              # all 71 tests
python manage.py test reservations # availability checking  (25 tests)
python manage.py test billing      # invoices and payments  (15 tests)
python manage.py test analytics    # the ML service         (31 tests)
```

What they cover:

- **Availability** — overlap arithmetic (back-to-back stays do not clash, partial
  overlaps do), cancelled and checked-out bookings releasing their rooms, maintenance
  rooms being unsellable, overbooking rejected at validation, a booking not clashing with
  itself when edited.
- **Billing** — line-item and tax arithmetic, meal and parking charges, part payments and
  balances, extras reopening a settled invoice, checking out twice not double-charging,
  and the full check-out → invoice → housekeeping → room-released flow.
- **ML service** — that a `Reservation` maps onto exactly the columns the pipelines
  expect, that derived values (lead time, weekend/week nights, special-request count) are
  right, that risk bands and staffing rules behave at their boundaries, and that
  **every function degrades gracefully when the model files are missing or corrupt**.

The ML tests that need real models skip themselves on a fresh clone, so the suite passes
before `ml/train.py` has ever been run.

---

## Notes and limitations

- **The models are trained on two Portuguese hotels, 2015–2017.** Applying them to a
  different hotel in a different market is a genuine extrapolation. The rescaling above
  is a bridge, not a substitute for retraining on the hotel's own data once enough has
  accumulated.
- **The `deposit_type` signal is partly an artefact.** "Non Refund" bookings cancel ~99%
  of the time in this dataset, largely because that is how the source hotel recorded
  write-offs — not because non-refundable deposits cause cancellations.
- **Feature importance favours high-cardinality columns.** Impurity-based importance
  overstates features like `country` that have many distinct values. Permutation
  importance would rank them more fairly.
- **The `country` feature does not transfer to this hotel.** It is one of the model's
  stronger signals — in the training data, *domestic* (Portuguese) guests cancel far more
  than overseas ones, who have committed flights. But `KEN` never appears in the training
  set, so the encoder treats Kenyan guests as an unknown category and the domestic-guest
  signal is simply lost. The model still works well on the features that do transfer
  (lead time, deposit type, special requests, rate), but this is a real reason the risk
  scores here skew lower than the dataset's own cancellation rate would suggest. It would
  resolve itself once the hotel has enough of its own bookings to retrain on.
- **Occupancy forecasts degrade with horizon.** The model leans on recent occupancy, so
  it is strongest over short horizons.
- **Deduplication changes the base rate.** Dropping 32,000 exact duplicates moves the
  cancellation rate from 37% to 28%. This is the right call for the booking-level models
  (identical rows in both train and test would leak), but it means the predicted
  probabilities are calibrated to the deduplicated population. The occupancy series
  deliberately keeps duplicates, because there each row is a real room sold.
- **This is a coursework build.** `DEBUG = True` and the secret key is in
  `config/settings.py`. Neither is suitable for deployment.
