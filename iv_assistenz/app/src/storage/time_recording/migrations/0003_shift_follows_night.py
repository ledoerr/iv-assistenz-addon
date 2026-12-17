"""ERF-18/ERF-19: Morgenstunden sind ihrer Nachtwache zugeordnet statt mit einer Bemerkung beschriftet.

Bestehende Morgenstunden sind an der bisherigen automatischen Bemerkung erkennbar. In offenen und eingereichten
Monaten entfällt die Bemerkung; in freigegebenen bleibt sie wie im archivierten Rapport.
"""

from datetime import timedelta

from django.db import migrations, models

REMARK = "Morgen nach Nachtwache"


def link_mornings(apps, schema_editor):
    Shift = apps.get_model("time_recording", "Shift")
    PayrollMonth = apps.get_model("time_recording", "PayrollMonth")
    approved = set(PayrollMonth.objects.filter(status="approved").values_list("employment_id", "year", "month"))
    nights = set(Shift.objects.filter(night_shift=True).values_list("employment_id", "date"))
    for e in Shift.objects.filter(remark=REMARK, night_shift=False):
        if (e.employment_id, e.date - timedelta(days=1)) not in nights:
            continue  # Nachtwache inzwischen gelöscht oder verschoben: gewöhnlicher Einsatz mit Bemerkung
        e.follows_night = True
        if (e.employment_id, e.date.year, e.date.month) not in approved:
            e.remark = ""
        e.save(update_fields=["follows_night", "remark"])


def restore_remarks(apps, schema_editor):
    apps.get_model("time_recording", "Shift").objects.filter(follows_night=True, remark="").update(remark=REMARK)


class Migration(migrations.Migration):

    dependencies = [("time_recording", "0002_shift_change")]

    operations = [
        migrations.AddField("shift", "follows_night",
                            models.BooleanField(default=False, verbose_name="Morgen nach Nachtwache")),
        migrations.RunPython(link_mornings, restore_remarks),
    ]
