"""
Tests for the ML service layer.

These do not check that the models are *accurate* -- that is the notebook's
job. They check that the integration is correct: that a Reservation is mapped
onto the right feature names, that predictions get stored, that the risk bands
are right, and above all that every function degrades gracefully when the
model files are not there.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from analytics import ml_service
from guests.models import Guest
from reservations.models import Reservation
from rooms.models import Room, RoomType


class MLServiceTestBase(TestCase):
    def setUp(self):
        # The loader caches by file path; clear it so one test's state cannot
        # leak into the next.
        ml_service.clear_cache()
        self.room_type = RoomType.objects.create(
            name="Double", code="B", base_price=Decimal("7000.00"), capacity=2
        )
        self.guest = Guest.objects.create(
            first_name="Mary", last_name="Otieno", phone="+254700000010",
            id_number="ID-7001", nationality="KEN",
        )
        self.reservation = Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=date(2026, 5, 1),
            check_in=date(2026, 6, 1), check_out=date(2026, 6, 5),
            adults=2, children=1, babies=0, meal="BB",
            deposit_type=Reservation.Deposit.NO_DEPOSIT,
            market_segment=Reservation.MarketSegment.ONLINE_TA,
            distribution_channel=Reservation.DistributionChannel.TA_TO,
            customer_type=Reservation.CustomerType.TRANSIENT,
            rate_per_night=Decimal("7500.00"),
            required_car_parking_spaces=1,
            special_requests="High floor\nLate check-in",
        )

    def tearDown(self):
        ml_service.clear_cache()


class FeatureMappingTestCase(MLServiceTestBase):
    """A Reservation must map onto exactly the columns the models expect."""

    def test_feature_names_match_what_the_models_were_trained_on(self):
        import sys
        from pathlib import Path
        from django.conf import settings

        sys.path.insert(0, str(Path(settings.BASE_DIR) / "ml"))
        import core as ml_core

        features = ml_service.reservation_features(self.reservation)
        expected = set(ml_core.CANCEL_NUMERIC) | set(ml_core.CANCEL_CATEGORICAL)
        self.assertEqual(
            set(features), expected,
            "reservation_features must supply every column the pipeline expects, "
            "and nothing extra.",
        )

    def test_derived_values_are_correct(self):
        features = ml_service.reservation_features(self.reservation)
        self.assertEqual(features["lead_time"], 31)
        self.assertEqual(features["total_nights"], 4)
        self.assertEqual(features["total_guests"], 3)
        self.assertEqual(features["arrival_date_month"], "June")
        self.assertEqual(features["arrival_date_year"], 2026)
        self.assertEqual(features["arrival_date_day_of_month"], 1)
        self.assertEqual(features["reserved_room_type"], "B")
        self.assertEqual(features["country"], "KEN")
        # `adr` is converted onto the models' price scale before it is handed
        # over -- the models were trained on euro prices, this hotel quotes
        # shillings. See ml_service.price_scale().
        self.assertAlmostEqual(
            features["adr"], 7500.0 / ml_service.price_scale(), places=4
        )
        self.assertLess(
            features["adr"], 1000,
            "converted ADR must land inside the range the models were trained on",
        )

    def test_weekend_and_week_nights_split_correctly(self):
        # 2026-06-01 is a Monday, so a 4-night stay has no Fri/Sat night.
        features = ml_service.reservation_features(self.reservation)
        self.assertEqual(features["stays_in_weekend_nights"], 0)
        self.assertEqual(features["stays_in_week_nights"], 4)

    def test_special_requests_are_counted_not_passed_as_text(self):
        features = ml_service.reservation_features(self.reservation)
        self.assertEqual(features["total_of_special_requests"], 2)

    def test_special_request_count_is_capped_at_five(self):
        self.assertEqual(ml_service._count_special_requests("a\nb\nc\nd\ne\nf\ng"), 5)
        self.assertEqual(ml_service._count_special_requests(""), 0)
        self.assertEqual(ml_service._count_special_requests("\n\n  \n"), 0)

    def test_agent_and_company_flags_follow_the_market_segment(self):
        features = ml_service.reservation_features(self.reservation)
        self.assertEqual(features["has_agent"], 1)
        self.assertEqual(features["has_company"], 0)

        self.reservation.market_segment = Reservation.MarketSegment.CORPORATE
        features = ml_service.reservation_features(self.reservation)
        self.assertEqual(features["has_agent"], 0)
        self.assertEqual(features["has_company"], 1)

    def test_guest_history_is_passed_through(self):
        features = ml_service.reservation_features(self.reservation)
        self.assertEqual(features["is_repeated_guest"], 0)
        self.assertEqual(features["previous_cancellations"], 0)

        Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=date(2025, 1, 1), check_in=date(2025, 2, 1),
            check_out=date(2025, 2, 3), adults=1,
            status=Reservation.Status.CANCELLED, rate_per_night=Decimal("7000.00"),
        )
        features = ml_service.reservation_features(self.reservation)
        self.assertEqual(features["previous_cancellations"], 1)


class PriceScaleTestCase(MLServiceTestBase):
    """
    The hotel prices in shillings; the models were trained on euros. Getting
    this conversion wrong silently pushes every booking outside the range the
    models ever saw, so it is worth testing directly.
    """

    def test_conversion_round_trips(self):
        original = Decimal("7200.00")
        converted = ml_service.to_model_price(original)
        back = ml_service.to_hotel_price(converted)
        self.assertAlmostEqual(float(back), float(original), places=2)

    def test_converted_rate_lands_in_the_training_range(self):
        for rate in [4500, 7200, 18000, 32000]:
            converted = ml_service.to_model_price(rate)
            self.assertGreater(converted, 0)
            self.assertLess(
                converted, 1000,
                f"KSh {rate} converted to {converted:.1f}, outside the trained range",
            )

    def test_scale_falls_back_when_no_rooms_exist(self):
        """A brand-new install has no rooms yet; the scale must still be usable."""
        self.assertEqual(Room.objects.count(), 0)
        ml_service.price_scale.cache_clear()
        self.assertGreater(ml_service.price_scale(), 0)

    def test_scale_is_calibrated_from_the_hotels_own_prices(self):
        if not ml_service.models_available()["revenue"]:
            self.skipTest("revenue model not trained yet")
        for number in range(601, 606):
            Room.objects.create(number=str(number), floor=6, room_type=self.room_type)
        ml_service.price_scale.cache_clear()

        median_model_rate = ml_service.adr_bundle()["median_adr"]
        expected = float(self.room_type.base_price) / median_model_rate
        self.assertAlmostEqual(ml_service.price_scale(), expected, places=4)

    def test_zero_and_none_convert_safely(self):
        self.assertEqual(ml_service.to_model_price(0), 0.0)
        self.assertEqual(ml_service.to_model_price(None), 0.0)


class RiskBandTestCase(TestCase):
    def test_bands_map_to_the_right_labels(self):
        self.assertEqual(ml_service.risk_band(0.0), "low")
        self.assertEqual(ml_service.risk_band(0.39), "low")
        self.assertEqual(ml_service.risk_band(0.40), "medium")
        self.assertEqual(ml_service.risk_band(0.69), "medium")
        self.assertEqual(ml_service.risk_band(0.70), "high")
        self.assertEqual(ml_service.risk_band(1.0), "high")

    def test_thresholds_are_ordered(self):
        self.assertLess(ml_service.RISK_MEDIUM_THRESHOLD, ml_service.RISK_HIGH_THRESHOLD)


class StaffingRuleTestCase(TestCase):
    def test_empty_hotel_still_keeps_one_person_on_the_desk(self):
        plan = ml_service.recommend_staffing(0)
        self.assertEqual(plan["housekeepers"], 0)
        self.assertEqual(plan["front_desk"], 1)

    def test_housekeepers_scale_with_rooms(self):
        self.assertEqual(ml_service.recommend_staffing(15)["housekeepers"], 1)
        self.assertEqual(ml_service.recommend_staffing(16)["housekeepers"], 2)
        self.assertEqual(ml_service.recommend_staffing(45)["housekeepers"], 3)

    def test_front_desk_follows_the_occupancy_bands(self):
        self.assertEqual(ml_service.recommend_staffing(10)["front_desk"], 1)
        self.assertEqual(ml_service.recommend_staffing(25)["front_desk"], 2)
        self.assertEqual(ml_service.recommend_staffing(60)["front_desk"], 3)
        self.assertEqual(ml_service.recommend_staffing(120)["front_desk"], 4)

    def test_fractional_rooms_round_up(self):
        self.assertEqual(ml_service.recommend_staffing(15.1)["housekeepers"], 2)

    def test_total_is_the_sum_of_the_parts(self):
        plan = ml_service.recommend_staffing(60)
        self.assertEqual(
            plan["total_staff"],
            plan["housekeepers"] + plan["front_desk"] + plan["maintenance"],
        )


class GracefulDegradationTestCase(MLServiceTestBase):
    """With no model files on disk, nothing may raise."""

    def test_predictions_return_none_without_models(self):
        with mock.patch.object(ml_service, "_load", return_value=None):
            self.assertIsNone(ml_service.predict_cancellation_risk(self.reservation))
            self.assertIsNone(ml_service.predict_adr(self.reservation))

    def test_models_available_reports_everything_missing(self):
        with mock.patch.object(ml_service, "_load", return_value=None):
            self.assertEqual(
                ml_service.models_available(),
                {"cancellation": False, "revenue": False, "occupancy": False},
            )

    def test_score_reservation_clears_rather_than_crashes(self):
        with mock.patch.object(ml_service, "_load", return_value=None):
            result = ml_service.score_reservation(self.reservation)
        self.assertIsNone(result["cancellation_risk"])
        self.assertIsNone(result["risk_band"])
        self.reservation.refresh_from_db()
        self.assertIsNone(self.reservation.cancellation_risk)

    def test_forecast_falls_back_to_confirmed_bookings(self):
        Room.objects.create(number="401", floor=4, room_type=self.room_type)
        with mock.patch.object(ml_service, "_load", return_value=None):
            rows = ml_service.forecast_occupancy(days=7)
        self.assertEqual(len(rows), 7)
        for row in rows:
            self.assertIsNone(row["seasonal_rooms"])
            self.assertEqual(row["source"], "confirmed bookings only")
            self.assertIn("staffing", row)

    def test_a_broken_model_does_not_break_the_page(self):
        """A pipeline that raises must be caught, not propagated to the view."""
        broken = mock.MagicMock()
        broken["pipeline"].predict_proba.side_effect = RuntimeError("corrupt model")
        with mock.patch.object(ml_service, "cancellation_bundle", return_value=broken):
            self.assertIsNone(ml_service.predict_cancellation_risk(self.reservation))


class OnTheBooksTestCase(MLServiceTestBase):
    """The confirmed-occupancy floor underneath the forecast."""

    def setUp(self):
        super().setUp()
        for number in range(401, 411):
            Room.objects.create(
                number=str(number), floor=4, room_type=self.room_type
            )
        self.today = date.today()

    def book(self, start_offset, nights, risk=None, status=Reservation.Status.CONFIRMED):
        reservation = Reservation.objects.create(
            guest=self.guest, room_type=self.room_type,
            booking_date=self.today - timedelta(days=30),
            check_in=self.today + timedelta(days=start_offset),
            check_out=self.today + timedelta(days=start_offset + nights),
            adults=1, status=status, rate_per_night=Decimal("7000.00"),
        )
        if risk is not None:
            reservation.cancellation_risk = risk
            reservation.save(update_fields=["cancellation_risk"])
        return reservation

    def test_a_booking_counts_on_every_night_it_covers(self):
        self.book(start_offset=0, nights=3)
        booked = ml_service._on_the_books(self.today, 5)
        self.assertEqual(booked[self.today], 1.0)
        self.assertEqual(booked[self.today + timedelta(days=2)], 1.0)
        # The departure night is not occupied.
        self.assertEqual(booked[self.today + timedelta(days=3)], 0.0)

    def test_risk_discounts_the_contribution(self):
        self.book(start_offset=0, nights=1, risk=0.75)
        booked = ml_service._on_the_books(self.today, 2)
        self.assertAlmostEqual(booked[self.today], 0.25, places=6)

    def test_cancelled_bookings_do_not_count(self):
        self.book(start_offset=0, nights=2, status=Reservation.Status.CANCELLED)
        booked = ml_service._on_the_books(self.today, 3)
        self.assertEqual(booked[self.today], 0.0)

    def test_forecast_never_exceeds_the_room_count(self):
        for _ in range(30):
            self.book(start_offset=0, nights=2)
        rows = ml_service.forecast_occupancy(days=3)
        room_count = Room.objects.exclude(status=Room.Status.MAINTENANCE).count()
        for row in rows:
            self.assertLessEqual(row["predicted_rooms"], room_count)
            self.assertLessEqual(row["occupancy_rate"], 100.0)


class ExpectedRevenueTestCase(MLServiceTestBase):
    def test_revenue_is_discounted_by_cancellation_risk(self):
        self.reservation.predicted_adr = Decimal("1000.00")
        self.reservation.cancellation_risk = 0.25
        self.reservation.save()
        # 1000 x 4 nights x 0.75
        self.assertEqual(
            ml_service.expected_revenue([self.reservation]), Decimal("3000.00")
        )

    def test_unscored_bookings_count_in_full(self):
        self.reservation.predicted_adr = Decimal("1000.00")
        self.reservation.cancellation_risk = None
        self.reservation.save()
        self.assertEqual(
            ml_service.expected_revenue([self.reservation]), Decimal("4000.00")
        )

    def test_booked_rate_is_used_when_there_is_no_prediction(self):
        self.reservation.predicted_adr = None
        self.reservation.cancellation_risk = 0.5
        self.reservation.save()
        # 7500 x 4 x 0.5
        self.assertEqual(
            ml_service.expected_revenue([self.reservation]), Decimal("15000.00")
        )

    def test_empty_set_is_zero(self):
        self.assertEqual(ml_service.expected_revenue([]), Decimal("0.00"))


class LivePredictionTestCase(MLServiceTestBase):
    """
    Runs only when the trained models are actually present.

    Skipped on a fresh clone so the suite still passes before
    `python ml/train.py` has been run.
    """

    def test_cancellation_risk_is_a_probability(self):
        if not ml_service.models_available()["cancellation"]:
            self.skipTest("cancellation model not trained yet")
        risk = ml_service.predict_cancellation_risk(self.reservation)
        self.assertIsNotNone(risk)
        self.assertGreaterEqual(risk, 0.0)
        self.assertLessEqual(risk, 1.0)

    def test_predicted_adr_is_positive(self):
        if not ml_service.models_available()["revenue"]:
            self.skipTest("revenue model not trained yet")
        adr = ml_service.predict_adr(self.reservation)
        self.assertIsNotNone(adr)
        self.assertGreater(adr, Decimal("0"))

    def test_score_reservation_persists_both_predictions(self):
        available = ml_service.models_available()
        if not (available["cancellation"] and available["revenue"]):
            self.skipTest("models not trained yet")
        ml_service.score_reservation(self.reservation)
        self.reservation.refresh_from_db()
        self.assertIsNotNone(self.reservation.cancellation_risk)
        self.assertIsNotNone(self.reservation.predicted_adr)
        self.assertIsNotNone(self.reservation.risk_scored_at)
        self.assertIn(self.reservation.risk_band, {"low", "medium", "high"})

    def test_seasonal_forecast_produces_sensible_numbers(self):
        if not ml_service.models_available()["occupancy"]:
            self.skipTest("occupancy model not trained yet")
        for number in range(501, 521):
            Room.objects.create(number=str(number), floor=5, room_type=self.room_type)
        rows = ml_service.forecast_occupancy(days=30)
        self.assertEqual(len(rows), 30)
        self.assertTrue(any(row["seasonal_rooms"] is not None for row in rows))
        for row in rows:
            self.assertGreaterEqual(row["predicted_rooms"], 0)
            self.assertLessEqual(row["occupancy_rate"], 100.0)
            self.assertGreaterEqual(row["staffing"]["front_desk"], 1)
