"""Invoices, line items and payments."""

from decimal import Decimal

from django.db import models
from django.utils import timezone

#: Rounding unit for every monetary figure on an invoice. Money is handled as
#: Decimal throughout, never float, so that totals add up exactly; this is the
#: quantum each computed total is rounded to.
PENNY = Decimal("0.01")


class Invoice(models.Model):
    """
    The bill for one stay.

    Generated at check-out from the reservation's room nights, then topped up
    with any extras. Totals are stored rather than recalculated on the fly so
    that a historical invoice does not change if a room's price later does.
    """

    class Status(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PART_PAID = "part_paid", "Partly paid"
        PAID = "paid", "Paid"
        VOID = "void", "Void"

    STATUS_COLOURS = {
        Status.UNPAID: "danger",
        Status.PART_PAID: "warning",
        Status.PAID: "success",
        Status.VOID: "secondary",
    }

    number = models.CharField(max_length=16, unique=True, editable=False)
    reservation = models.OneToOneField(
        "reservations.Reservation", on_delete=models.PROTECT, related_name="invoice"
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.UNPAID
    )
    #: VAT / sales tax applied to the subtotal, as a percentage.
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("16.00"))
    issued_at = models.DateTimeField(default=timezone.now)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-issued_at"]

    def __str__(self) -> str:
        return self.number

    def save(self, *args, **kwargs):
        if not self.number:
            self.number = self._generate_number()
        super().save(*args, **kwargs)

    @staticmethod
    def _generate_number() -> str:
        year = timezone.now().year
        prefix = f"INV-{year}-"
        last = (
            Invoice.objects.filter(number__startswith=prefix)
            .order_by("-number")
            .values_list("number", flat=True)
            .first()
        )
        sequence = int(last.rsplit("-", 1)[1]) + 1 if last else 1
        return f"{prefix}{sequence:04d}"

    # -- Money ----------------------------------------------------------
    @property
    def subtotal(self) -> Decimal:
        """Every line item added up, before tax."""
        total = sum((item.line_total for item in self.items.all()), Decimal("0"))
        return total.quantize(PENNY)

    @property
    def tax_amount(self) -> Decimal:
        """VAT on the subtotal, at this invoice's own stored rate."""
        return (self.subtotal * self.tax_rate / Decimal("100")).quantize(PENNY)

    @property
    def total(self) -> Decimal:
        """What the stay costs in full: subtotal plus tax."""
        return (self.subtotal + self.tax_amount).quantize(PENNY)

    @property
    def amount_paid(self) -> Decimal:
        """Every payment received against this invoice, added up."""
        total = sum((p.amount for p in self.payments.all()), Decimal("0"))
        return total.quantize(PENNY)

    @property
    def balance(self) -> Decimal:
        """What the guest still owes. Never negative on the display side."""
        return (self.total - self.amount_paid).quantize(PENNY)

    @property
    def is_settled(self) -> bool:
        """True once nothing is owed. Uses <= so an overpayment still counts."""
        return self.balance <= Decimal("0")

    @property
    def status_colour(self) -> str:
        """Bootstrap contextual class for this invoice's status badge."""
        return self.STATUS_COLOURS.get(self.status, "secondary")

    def refresh_status(self) -> None:
        """Recompute paid / part-paid / unpaid after a payment is recorded."""
        if self.status == self.Status.VOID:
            return
        paid = self.amount_paid
        if paid <= Decimal("0"):
            self.status = self.Status.UNPAID
        elif paid >= self.total:
            self.status = self.Status.PAID
        else:
            self.status = self.Status.PART_PAID
        self.save(update_fields=["status"])


class InvoiceItem(models.Model):
    """One line on an invoice: room nights, a minibar charge, a laundry bill."""

    class Category(models.TextChoices):
        ACCOMMODATION = "accommodation", "Accommodation"
        MEALS = "meals", "Meals"
        LAUNDRY = "laundry", "Laundry"
        MINIBAR = "minibar", "Minibar"
        PARKING = "parking", "Parking"
        OTHER = "other", "Other"

    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="items")
    category = models.CharField(
        max_length=20, choices=Category.choices, default=Category.OTHER
    )
    description = models.CharField(max_length=200)
    quantity = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("1"))
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.description} x{self.quantity}"

    @property
    def line_total(self) -> Decimal:
        return (self.quantity * self.unit_price).quantize(PENNY)


class Payment(models.Model):
    """Money received against an invoice."""

    class Method(models.TextChoices):
        CASH = "cash", "Cash"
        CARD = "card", "Card"
        MPESA = "mpesa", "M-Pesa"
        BANK = "bank", "Bank transfer"

    invoice = models.ForeignKey(
        Invoice, on_delete=models.CASCADE, related_name="payments"
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    method = models.CharField(max_length=20, choices=Method.choices, default=Method.CASH)
    reference = models.CharField(
        max_length=60,
        blank=True,
        help_text="Transaction code, e.g. the M-Pesa confirmation code.",
    )
    received_at = models.DateTimeField(default=timezone.now)
    received_by = models.ForeignKey(
        "auth.User", on_delete=models.SET_NULL, null=True, blank=True
    )

    class Meta:
        ordering = ["-received_at"]

    def __str__(self) -> str:
        return f"{self.get_method_display()} {self.amount}"
