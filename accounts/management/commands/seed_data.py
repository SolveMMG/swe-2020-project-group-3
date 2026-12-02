"""
Populate the database with a realistic demo hotel.

    python manage.py seed_data            # wipe and reseed
    python manage.py seed_data --keep     # add to what is already there
    python manage.py seed_data --no-score # skip the ML scoring pass (faster)

Creates one user per role, ~50 rooms across six types, ~300 guests, and a
spread of past, current and future reservations so that every page and chart
in the app has something to show. Demo credentials are printed at the end.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from accounts.models import Role, StaffProfile
from billing.models import Invoice, InvoiceItem, Payment
from billing.services import build_invoice_for_stay
from guests.models import Guest
from housekeeping.models import HousekeepingTask
from reservations.models import Reservation
from rooms.models import Room, RoomType

# One seed so the demo data is the same for everybody in the group.
SEED = 42

DEMO_PASSWORD = "hotel1234"

DEMO_USERS = [
    ("manager", "Amina", "Okello", Role.MANAGER, "EMP-001", "+254 712 000001"),
    ("reception", "Brian", "Mwangi", Role.RECEPTIONIST, "EMP-002", "+254 712 000002"),
    ("reception2", "Cynthia", "Achieng", Role.RECEPTIONIST, "EMP-003", "+254 712 000003"),
    ("housekeeping", "Daniel", "Kiptoo", Role.HOUSEKEEPING, "EMP-004", "+254 712 000004"),
    ("housekeeping2", "Esther", "Wanjiru", Role.HOUSEKEEPING, "EMP-005", "+254 712 000005"),
]

# (name, code, base price, capacity, how many rooms to build)
ROOM_TYPES = [
    ("Single", "A", Decimal("4500.00"), 1, 12),
    ("Double", "B", Decimal("7200.00"), 2, 16),
    ("Twin", "C", Decimal("7800.00"), 2, 8),
    ("Family", "D", Decimal("11500.00"), 4, 7),
    ("Executive Suite", "E", Decimal("18000.00"), 3, 5),
    ("Presidential Suite", "F", Decimal("32000.00"), 4, 2),
]

FIRST_NAMES = [
    "Aisha", "Brian", "Cynthia", "David", "Esther", "Felix", "Grace", "Hassan",
    "Irene", "James", "Kevin", "Lydia", "Moses", "Nancy", "Oscar", "Patience",
    "Quentin", "Ruth", "Samuel", "Teresa", "Umar", "Violet", "Wycliffe", "Yvonne",
    "Zachary", "Beatrice", "Collins", "Dorcas", "Elijah", "Faith", "George",
    "Hellen", "Isaac", "Joyce", "Kelvin", "Lucy", "Martin", "Naomi", "Peter",
    "Rachel", "Simon", "Tabitha", "Victor", "Winnie", "Alice", "Bernard",
    "Caroline", "Dennis", "Emily", "Francis",
]

LAST_NAMES = [
    "Omondi", "Kamau", "Achieng", "Mwangi", "Otieno", "Wanjiru", "Kiptoo",
    "Njoroge", "Adhiambo", "Muthoni", "Barasa", "Chebet", "Gitonga", "Hassan",
    "Juma", "Kariuki", "Langat", "Maina", "Nduta", "Ochieng", "Peters",
    "Rotich", "Sang", "Thuo", "Wafula", "Yusuf", "Abdi", "Bett", "Cheruiyot",
    "Dida", "Ekiru", "Gachui", "Ibrahim", "Kibet", "Lelei",
]

NATIONALITIES = (
    ["KEN"] * 42 + ["UGA"] * 8 + ["TZA"] * 8 + ["GBR"] * 10 + ["USA"] * 8
    + ["DEU"] * 5 + ["FRA"] * 5 + ["IND"] * 5 + ["CHN"] * 4 + ["ZAF"] * 5
)

SPECIAL_REQUESTS = [
    "", "", "", "",
    "High floor",
    "Late check-in",
    "Extra pillows",
    "Quiet room\nAway from the lift",
    "Airport transfer required",
    "Cot for infant\nHigh chair at breakfast",
    "Room with a view",
    "Early check-in if possible\nVegetarian breakfast",
]


class Command(BaseCommand):
    help = "Create demo users, rooms, guests, reservations, invoices and tasks."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep",
            action="store_true",
            help="Add to the existing data instead of clearing it first.",
        )
        parser.add_argument(
            "--guests", type=int, default=300, help="How many guests to create."
        )
        parser.add_argument(
            "--no-score",
            action="store_true",
            help="Skip running the ML models over the seeded reservations.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        random.seed(SEED)
        self.today = date.today()

        if not options["keep"]:
            self._clear()

        self._create_groups()
        users = self._create_users()
        room_types = self._create_room_types()
        rooms = self._create_rooms(room_types)
        guests = self._create_guests(options["guests"])
        reservations = self._create_reservations(guests, room_types, rooms)
        self._create_invoices_and_payments(reservations, users)
        self._create_housekeeping(rooms, users)

        if not options["no_score"]:
            self._score_reservations()

        self._report(users)

    # ------------------------------------------------------------------
    def _clear(self):
        self.stdout.write("Clearing existing data...")
        Payment.objects.all().delete()
        InvoiceItem.objects.all().delete()
        Invoice.objects.all().delete()
        HousekeepingTask.objects.all().delete()
        Reservation.objects.all().delete()
        Guest.objects.all().delete()
        Room.objects.all().delete()
        RoomType.objects.all().delete()
        StaffProfile.objects.all().delete()
        User.objects.filter(is_superuser=False).delete()

    def _create_groups(self):
        Role.ensure_groups()

    def _create_users(self) -> dict[str, User]:
        from django.contrib.auth.models import Group

        created = {}
        for username, first, last, role, employee_no, phone in DEMO_USERS:
            user, _ = User.objects.get_or_create(
                username=username,
                defaults={
                    "first_name": first,
                    "last_name": last,
                    "email": f"{username}@serenitygrand.example",
                    "is_staff": role == Role.MANAGER,
                },
            )
            user.set_password(DEMO_PASSWORD)
            user.save()
            user.groups.set([Group.objects.get(name=role)])
            StaffProfile.objects.update_or_create(
                user=user, defaults={"employee_number": employee_no, "phone": phone}
            )
            created[username] = user
        self.stdout.write(f"  {len(created)} staff accounts")
        return created

    def _create_room_types(self) -> list[RoomType]:
        types = []
        for name, code, price, capacity, _ in ROOM_TYPES:
            room_type, _ = RoomType.objects.get_or_create(
                name=name,
                defaults={
                    "code": code,
                    "base_price": price,
                    "capacity": capacity,
                    "description": f"{name} room sleeping up to {capacity}.",
                },
            )
            types.append(room_type)
        self.stdout.write(f"  {len(types)} room types")
        return types

    def _create_rooms(self, room_types: list[RoomType]) -> list[Room]:
        rooms = []
        number = 101
        floor = 1
        for room_type, (_, _, _, _, count) in zip(room_types, ROOM_TYPES):
            for _ in range(count):
                if number % 100 > 20:  # 20 rooms per floor, then move up
                    floor += 1
                    number = floor * 100 + 1
                room = Room.objects.create(
                    number=str(number), floor=floor, room_type=room_type
                )
                rooms.append(room)
                number += 1
        # A couple of rooms out of service makes the dashboard realistic.
        for room in random.sample(rooms, 2):
            room.status = Room.Status.MAINTENANCE
            room.notes = "Air-conditioning unit awaiting a replacement part."
            room.save(update_fields=["status", "notes"])
        self.stdout.write(f"  {len(rooms)} rooms")
        return rooms

    def _create_guests(self, count: int) -> list[Guest]:
        guests = []
        for index in range(count):
            first = random.choice(FIRST_NAMES)
            last = random.choice(LAST_NAMES)
            nationality = random.choice(NATIONALITIES)
            id_type = (
                Guest.IDType.NATIONAL_ID
                if nationality == "KEN"
                else Guest.IDType.PASSPORT
            )
            guests.append(
                Guest(
                    first_name=first,
                    last_name=last,
                    email=f"{first.lower()}.{last.lower()}{index}@example.com",
                    phone=f"+254 7{random.randint(10, 99)} {random.randint(100000, 999999)}",
                    id_type=id_type,
                    id_number=f"{'ID' if id_type == Guest.IDType.NATIONAL_ID else 'P'}"
                    f"{random.randint(1000000, 9999999)}-{index}",
                    nationality=nationality,
                    address=f"{random.randint(1, 400)} {random.choice(LAST_NAMES)} Road",
                    date_of_birth=date(
                        random.randint(1960, 2004),
                        random.randint(1, 12),
                        random.randint(1, 28),
                    ),
                )
            )
        Guest.objects.bulk_create(guests)
        guests = list(Guest.objects.all())
        self.stdout.write(f"  {len(guests)} guests")
        return guests

    def _create_reservations(
        self, guests: list[Guest], room_types: list[RoomType], rooms: list[Room]
    ) -> list[Reservation]:
        """
        Build bookings across three windows:

        * **past** -- checked out or cancelled, so revenue and history charts
          have something in them;
        * **current** -- checked in right now, so occupancy is non-zero;
        * **future** -- confirmed and pending arrivals, so the forecast,
          arrivals list and risk pages are populated.
        """
        reservations: list[Reservation] = []
        rooms_by_type: dict[int, list[Room]] = {}
        for room in rooms:
            rooms_by_type.setdefault(room.room_type_id, []).append(room)

        # Track which room is busy on which nights so we never double-book.
        occupied: dict[int, set[date]] = {room.pk: set() for room in rooms}

        def pick_room(room_type: RoomType, start: date, end: date) -> Room | None:
            nights = {start + timedelta(days=i) for i in range((end - start).days)}
            candidates = [
                r
                for r in rooms_by_type.get(room_type.pk, [])
                if r.status != Room.Status.MAINTENANCE and not (occupied[r.pk] & nights)
            ]
            if not candidates:
                return None
            chosen = random.choice(candidates)
            occupied[chosen.pk] |= nights
            return chosen

        def make(check_in: date, nights: int, status: str) -> Reservation | None:
            check_out = check_in + timedelta(days=nights)
            room_type = random.choices(
                room_types, weights=[12, 16, 8, 7, 5, 2], k=1
            )[0]
            room = pick_room(room_type, check_in, check_out)
            if room is None:
                return None

            guest = random.choice(guests)
            # Weighted towards short leads, as real bookings are, but with a
            # genuine long tail -- lead time is the strongest cancellation
            # driver, so without the tail every booking scores as low risk.
            lead = random.choices(
                [0, 1, 3, 7, 14, 21, 30, 45, 60, 90, 120, 180, 250, 330],
                weights=[6, 8, 10, 12, 11, 9, 9, 8, 7, 6, 5, 4, 3, 2],
                k=1,
            )[0]
            booking_date = check_in - timedelta(days=lead)

            adults = min(random.choice([1, 1, 2, 2, 2, 3]), room_type.capacity)
            children = (
                random.choice([0, 0, 0, 1, 2])
                if room_type.capacity - adults > 0
                else 0
            )
            children = min(children, room_type.capacity - adults)

            # Deposit terms track lead time, as they do in a real hotel: a
            # booking taken ten months out is far more likely to be sold on
            # non-refundable terms than a walk-in. This correlation is what
            # produces a believable spread of cancellation risk -- without it
            # the risky factors never stack and every booking scores as low.
            if lead >= 120:
                deposit_weights = [52, 45, 3]
            elif lead >= 45:
                deposit_weights = [72, 25, 3]
            else:
                deposit_weights = [92, 6, 2]
            deposit = random.choices(
                [d[0] for d in Reservation.Deposit.choices], weights=deposit_weights, k=1
            )[0]

            segment = random.choices(
                [
                    Reservation.MarketSegment.ONLINE_TA,
                    Reservation.MarketSegment.OFFLINE_TA,
                    Reservation.MarketSegment.DIRECT,
                    Reservation.MarketSegment.CORPORATE,
                    Reservation.MarketSegment.GROUPS,
                ],
                # Far-out bookings come through agents and tour groups; late
                # ones are mostly direct and corporate.
                weights=[40, 18, 10, 8, 24] if lead >= 120 else [42, 14, 22, 14, 8],
                k=1,
            )[0]
            channel = {
                Reservation.MarketSegment.ONLINE_TA: Reservation.DistributionChannel.TA_TO,
                Reservation.MarketSegment.OFFLINE_TA: Reservation.DistributionChannel.TA_TO,
                Reservation.MarketSegment.DIRECT: Reservation.DistributionChannel.DIRECT,
                Reservation.MarketSegment.CORPORATE: Reservation.DistributionChannel.CORPORATE,
                Reservation.MarketSegment.GROUPS: Reservation.DistributionChannel.TA_TO,
            }[segment]

            # Rate varies around the base price, higher at weekends.
            weekend_boost = Decimal("1.15") if check_in.weekday() >= 4 else Decimal("1.0")
            variation = Decimal(str(round(random.uniform(0.88, 1.18), 3)))
            rate = (room_type.base_price * variation * weekend_boost).quantize(
                Decimal("0.01")
            )

            reservation = Reservation(
                guest=guest,
                room_type=room_type,
                room=room if status in {
                    Reservation.Status.CHECKED_IN, Reservation.Status.CHECKED_OUT
                } else None,
                status=status,
                booking_date=booking_date,
                check_in=check_in,
                check_out=check_out,
                adults=adults,
                children=children,
                babies=random.choice([0, 0, 0, 0, 1]),
                meal=random.choices(
                    [m[0] for m in Reservation.Meal.choices], weights=[70, 15, 5, 10], k=1
                )[0],
                deposit_type=deposit,
                market_segment=segment,
                distribution_channel=channel,
                customer_type=random.choices(
                    [c[0] for c in Reservation.CustomerType.choices],
                    weights=[72, 20, 6, 2],
                    k=1,
                )[0],
                rate_per_night=rate,
                required_car_parking_spaces=random.choices([0, 1], weights=[88, 12], k=1)[0],
                days_in_waiting_list=random.choices([0, 0, 0, 2, 7], weights=[85, 5, 5, 3, 2], k=1)[0],
                special_requests=random.choice(SPECIAL_REQUESTS),
                booking_changes=random.choices([0, 0, 0, 1, 2], weights=[75, 10, 5, 7, 3], k=1)[0],
            )
            if status == Reservation.Status.CHECKED_OUT:
                reservation.checked_in_at = timezone.make_aware(
                    timezone.datetime.combine(check_in, timezone.datetime.min.time())
                ) + timedelta(hours=14)
                reservation.checked_out_at = timezone.make_aware(
                    timezone.datetime.combine(check_out, timezone.datetime.min.time())
                ) + timedelta(hours=11)
            elif status == Reservation.Status.CHECKED_IN:
                reservation.checked_in_at = timezone.now() - timedelta(days=1)
            elif status == Reservation.Status.CANCELLED:
                reservation.cancelled_at = timezone.now() - timedelta(
                    days=random.randint(1, 30)
                )
                reservation.cancellation_reason = random.choice(
                    ["Change of plans", "Found a cheaper rate", "Trip postponed",
                     "Flight cancelled", ""]
                )
                reservation.room = None

            reservation.save()
            return reservation

        # --- Past stays (the last 6 months) -----------------------------
        for _ in range(260):
            start = self.today - timedelta(days=random.randint(2, 180))
            nights = random.choices([1, 2, 3, 4, 5, 7], weights=[20, 30, 20, 12, 10, 8], k=1)[0]
            if start + timedelta(days=nights) >= self.today:
                continue
            reservation = make(start, nights, Reservation.Status.CHECKED_OUT)
            if reservation:
                reservations.append(reservation)

        # --- Stays that departed earlier this month ----------------------
        # Without these the dashboard's "revenue this month" reads zero when
        # the demo is run in the first few days of a month, which looks broken
        # even though it is arithmetically correct.
        days_into_month = self.today.day
        for _ in range(max(12, days_into_month)):
            nights = random.choices([1, 2, 3, 4, 5], weights=[22, 32, 22, 14, 10], k=1)[0]
            departure_offset = random.randint(0, max(days_into_month - 1, 0))
            start = self.today - timedelta(days=departure_offset + nights)
            if start + timedelta(days=nights) >= self.today:
                continue
            reservation = make(start, nights, Reservation.Status.CHECKED_OUT)
            if reservation:
                reservations.append(reservation)

        # --- Cancellations in the same window ---------------------------
        for _ in range(90):
            start = self.today - timedelta(days=random.randint(1, 180))
            nights = random.choice([1, 2, 3, 4, 5])
            reservation = make(start, nights, Reservation.Status.CANCELLED)
            if reservation:
                reservations.append(reservation)

        # --- Currently in house -----------------------------------------
        for _ in range(22):
            start = self.today - timedelta(days=random.randint(1, 4))
            nights = random.randint(3, 9)
            if start + timedelta(days=nights) <= self.today:
                continue
            reservation = make(start, nights, Reservation.Status.CHECKED_IN)
            if reservation:
                reservations.append(reservation)
                reservation.room.status = Room.Status.OCCUPIED
                reservation.room.save(update_fields=["status"])

        # --- Departing today --------------------------------------------
        for _ in range(5):
            nights = random.randint(2, 5)
            start = self.today - timedelta(days=nights)
            reservation = make(start, nights, Reservation.Status.CHECKED_IN)
            if reservation:
                reservations.append(reservation)
                reservation.room.status = Room.Status.OCCUPIED
                reservation.room.save(update_fields=["status"])

        # --- Arrivals today ---------------------------------------------
        for _ in range(7):
            nights = random.randint(1, 6)
            reservation = make(self.today, nights, Reservation.Status.CONFIRMED)
            if reservation:
                reservations.append(reservation)

        # --- Future bookings (next 90 days) ------------------------------
        for _ in range(170):
            start = self.today + timedelta(days=random.randint(1, 90))
            nights = random.choices([1, 2, 3, 4, 5, 7], weights=[18, 30, 22, 12, 10, 8], k=1)[0]
            status = random.choices(
                [Reservation.Status.CONFIRMED, Reservation.Status.PENDING],
                weights=[85, 15],
                k=1,
            )[0]
            reservation = make(start, nights, status)
            if reservation:
                reservations.append(reservation)

        # Mark guests with a completed stay as returning.
        stayed = Reservation.objects.filter(
            status=Reservation.Status.CHECKED_OUT
        ).values_list("guest_id", flat=True)
        Guest.objects.filter(pk__in=set(stayed)).update(is_repeated_guest=True)

        self.stdout.write(f"  {len(reservations)} reservations")
        return reservations

    def _create_invoices_and_payments(self, reservations, users):
        receptionist = users.get("reception")
        invoiced = 0
        paid = 0
        for reservation in reservations:
            if reservation.status != Reservation.Status.CHECKED_OUT:
                continue
            invoice = build_invoice_for_stay(reservation)
            invoice.issued_at = timezone.make_aware(
                timezone.datetime.combine(
                    reservation.check_out, timezone.datetime.min.time()
                )
            ) + timedelta(hours=11)
            invoice.save(update_fields=["issued_at"])
            invoiced += 1

            # Most bills are settled; a few are left part-paid or unpaid so the
            # outstanding-balance figures are not all zero.
            outcome = random.choices(["full", "part", "none"], weights=[82, 12, 6], k=1)[0]
            if outcome == "none":
                continue
            amount = (
                invoice.total
                if outcome == "full"
                else (invoice.total * Decimal("0.5")).quantize(Decimal("0.01"))
            )
            method = random.choices(
                [Payment.Method.MPESA, Payment.Method.CARD, Payment.Method.CASH,
                 Payment.Method.BANK],
                weights=[40, 35, 18, 7],
                k=1,
            )[0]
            Payment.objects.create(
                invoice=invoice,
                amount=amount,
                method=method,
                reference=(
                    f"Q{random.randint(10000000, 99999999)}"
                    if method == Payment.Method.MPESA
                    else ""
                ),
                received_at=invoice.issued_at,
                received_by=receptionist,
            )
            invoice.refresh_status()
            paid += 1

        self.stdout.write(f"  {invoiced} invoices ({paid} with payments)")

    def _create_housekeeping(self, rooms, users):
        """Open cleaning jobs so the housekeeping queue is not empty."""
        housekeepers = [users[k] for k in ("housekeeping", "housekeeping2") if k in users]
        available = [r for r in rooms if r.status == Room.Status.AVAILABLE]
        created = 0

        for room in random.sample(available, min(6, len(available))):
            room.status = Room.Status.CLEANING
            room.save(update_fields=["status"])
            HousekeepingTask.objects.create(
                room=room,
                kind=HousekeepingTask.Kind.DEPARTURE_CLEAN,
                status=random.choice(
                    [HousekeepingTask.Status.PENDING, HousekeepingTask.Status.IN_PROGRESS]
                ),
                priority=random.choices(
                    [HousekeepingTask.Priority.NORMAL, HousekeepingTask.Priority.HIGH],
                    weights=[75, 25],
                    k=1,
                )[0],
                assigned_to=random.choice(housekeepers + [None]) if housekeepers else None,
                notes="Departure clean.",
            )
            created += 1

        # Plus a handful of completed ones for the history tables.
        for room in random.sample(rooms, min(10, len(rooms))):
            HousekeepingTask.objects.create(
                room=room,
                kind=random.choice(
                    [HousekeepingTask.Kind.DEPARTURE_CLEAN, HousekeepingTask.Kind.STAYOVER_CLEAN]
                ),
                status=HousekeepingTask.Status.DONE,
                assigned_to=random.choice(housekeepers) if housekeepers else None,
                completed_by=random.choice(housekeepers) if housekeepers else None,
                completed_at=timezone.now() - timedelta(days=random.randint(1, 20)),
            )
            created += 1

        self.stdout.write(f"  {created} housekeeping tasks")

    def _score_reservations(self):
        """Run the ML models over every booking so the risk badges are filled in."""
        from analytics import ml_service

        available = ml_service.models_available()
        if not available["cancellation"] and not available["revenue"]:
            self.stdout.write(
                self.style.WARNING(
                    "  ML models not found -- skipping scoring. "
                    "Run `python ml/train.py`, then `python manage.py seed_data`."
                )
            )
            return

        self.stdout.write("  scoring reservations with the ML models...")
        # Hold on to the same objects the scorer wrote onto -- re-querying here
        # would hand bulk_update a fresh, unscored copy of every row.
        booked = list(Reservation.objects.select_related("guest", "room_type"))
        scored = 0
        for reservation in booked:
            result = ml_service.score_reservation(reservation, save=False)
            if result["cancellation_risk"] is not None or result["predicted_adr"] is not None:
                scored += 1
        # One bulk write rather than a save per booking.
        Reservation.objects.bulk_update(
            booked,
            ["cancellation_risk", "predicted_adr", "risk_scored_at"],
            batch_size=500,
        )
        self.stdout.write(f"  {scored} reservations scored")

    def _report(self, users):
        from analytics import ml_service

        self.stdout.write("")
        self.stdout.write(self.style.SUCCESS("Demo data created."))
        self.stdout.write("")
        self.stdout.write("  Demo logins (password for all: " + DEMO_PASSWORD + ")")
        self.stdout.write("  " + "-" * 58)
        self.stdout.write(f"  {'Username':<16}{'Role':<18}{'Name'}")
        for username, first, last, role, _, _ in DEMO_USERS:
            self.stdout.write(f"  {username:<16}{role:<18}{first} {last}")
        self.stdout.write("  " + "-" * 58)
        self.stdout.write("")
        self.stdout.write(
            f"  Rooms {Room.objects.count()} | Guests {Guest.objects.count()} | "
            f"Reservations {Reservation.objects.count()} | "
            f"Invoices {Invoice.objects.count()} | "
            f"Open tasks {HousekeepingTask.objects.exclude(status='done').count()}"
        )
        scored = Reservation.objects.filter(cancellation_risk__isnull=False).count()
        self.stdout.write(f"  Reservations with a risk score: {scored}")
        self.stdout.write(f"  Models loaded: {ml_service.models_available()}")
        self.stdout.write("")
        self.stdout.write("  Start the server with:  python manage.py runserver")
        self.stdout.write("")
