from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand

from inventory.decorators import ADMIN_GROUP_NAME, SALES_STAFF_GROUP_NAME


class Command(BaseCommand):
    help = "Creates the 'Admin' and 'Sales Staff' groups used for role-based access control."

    def handle(self, *args, **options):
        for name in (ADMIN_GROUP_NAME, SALES_STAFF_GROUP_NAME):
            _, created = Group.objects.get_or_create(name=name)
            if created:
                self.stdout.write(self.style.SUCCESS(f"Created group '{name}'."))
            else:
                self.stdout.write(f"Group '{name}' already exists - skipping.")
