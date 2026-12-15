"""HE-12: Versionen eingereichter Quartale statt eines Status pro Quartal.

Eingereichte Quartale werden zu Version 1 ohne Snapshot und ohne Kontrollblatt (vor der Versionierung
eingereicht, `snapshot = {"legacy": true}`); Quartale ohne Datum «eingereicht am» entfallen.
"""

import django.db.models.deletion
import storage.helplessness_allowance.models
from django.conf import settings
from django.db import migrations, models


def copy_submitted_quarters(apps, schema_editor):
    QuarterStatus = apps.get_model("helplessness_allowance", "QuarterStatus")
    QuarterSubmission = apps.get_model("helplessness_allowance", "QuarterSubmission")
    for q in QuarterStatus.objects.filter(submitted_on__isnull=False):
        QuarterSubmission.objects.create(
            insured_person_id=q.insured_person_id, year=q.year, quarter=q.quarter, version=1,
            submitted_on=q.submitted_on, amount_submitted=q.amount_submitted or 0,
            amount_received=q.amount_received, remark=q.remark, snapshot={"legacy": True})


class Migration(migrations.Migration):

    dependencies = [
        ('helplessness_allowance', '0003_location_abbreviation'),
        ('master_data', '0004_abbreviation'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='QuarterSubmission',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('year', models.PositiveIntegerField(verbose_name='jahr')),
                ('quarter', models.PositiveSmallIntegerField(choices=[(1, 'Q1'), (2, 'Q2'), (3, 'Q3'), (4, 'Q4')], verbose_name='quartal')),
                ('version', models.PositiveIntegerField(default=1)),
                ('submitted_on', models.DateField(verbose_name='eingereicht am')),
                ('amount_submitted', models.DecimalField(decimal_places=2, max_digits=10, verbose_name='Betrag eingereicht')),
                ('amount_received', models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True, verbose_name='Betrag erhalten')),
                ('remark', models.CharField(blank=True, max_length=300, verbose_name='bemerkung')),
                ('snapshot', models.JSONField(default=dict, verbose_name='daten')),
                ('pdf_control_sheet', models.FileField(blank=True, upload_to=storage.helplessness_allowance.models._submission_path, verbose_name='kontrollblatt')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='erstellt am')),
                ('reopened_at', models.DateTimeField(blank=True, null=True, verbose_name='zur korrektur geöffnet am')),
                ('reopen_reason', models.CharField(blank=True, max_length=300, verbose_name='grund der korrektur')),
                ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='erstellt von')),
                ('insured_person', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='quarters', to='master_data.insuredperson', verbose_name='betreute person')),
                ('reopened_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL, verbose_name='geöffnet von')),
            ],
            options={
                'verbose_name': 'HE-Quartal (Version)',
                'verbose_name_plural': 'HE-Quartale (Versionen)',
                'ordering': ['insured_person', '-year', '-quarter', '-version'],
            },
        ),
        migrations.RunPython(copy_submitted_quarters, migrations.RunPython.noop),
        migrations.DeleteModel(
            name='QuarterStatus',
        ),
        migrations.AddConstraint(
            model_name='quartersubmission',
            constraint=models.UniqueConstraint(fields=('insured_person', 'year', 'quarter', 'version'), name='unique_quarter_version'),
        ),
    ]
