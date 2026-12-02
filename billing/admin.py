from django.contrib import admin

from billing.models import Invoice, InvoiceItem, Payment


class InvoiceItemInline(admin.TabularInline):
    model = InvoiceItem
    extra = 0


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = ["number", "reservation", "status", "issued_at"]
    list_filter = ["status"]
    search_fields = ["number", "reservation__reference"]
    inlines = [InvoiceItemInline, PaymentInline]
