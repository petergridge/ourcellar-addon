from django.db import transaction
from django.utils import timezone

from . import models


class InventoryTransitionError(ValueError):
    pass


@transaction.atomic
def reserve_bottle(inventory, location, request, user=None):
    inventory = models.Inventory.objects.select_for_update().get(pk=inventory.pk)
    location = models.Location.objects.select_for_update().get(pk=location.pk)
    if inventory.status != models.Inventory.INSTOCK or inventory.request_id is not None:
        raise InventoryTransitionError('Bottle is no longer available.')
    inventory.status = models.Inventory.RESERVED
    inventory.request = request
    inventory.last_actioned = timezone.now()
    inventory.last_actioned_by = user
    inventory.save(update_fields=['status', 'request', 'last_actioned', 'last_actioned_by'])
    models.RequestInventory.objects.get_or_create(
        request=request,
        location=location,
        inventory=inventory,
    )
    return inventory


@transaction.atomic
def supply_bottle(inventory, location, slot, request, user=None):
    inventory = models.Inventory.objects.select_for_update().get(pk=inventory.pk)
    location = models.Location.objects.select_for_update().get(pk=location.pk)
    inventory_field = 'inventory' if slot == 1 else 'inventory2'
    if inventory.status not in (models.Inventory.RESERVED, models.Inventory.INSTOCK):
        raise InventoryTransitionError('Bottle cannot be supplied from its current status.')
    if getattr(location, inventory_field + '_id') != inventory.pk:
        raise InventoryTransitionError('Bottle is no longer in the selected slot.')
    inventory.status = models.Inventory.SUPPLIED
    inventory.request = request
    inventory.last_actioned = timezone.now()
    inventory.last_actioned_by = user
    inventory.save(update_fields=['status', 'request', 'last_actioned', 'last_actioned_by'])
    setattr(location, inventory_field, None)
    location.save(update_fields=[inventory_field])
    models.InventoryLocation.objects.filter(inventory=inventory).delete()
    models.RequestInventory.objects.update_or_create(
        request=request,
        inventory=inventory,
        defaults={'location': location},
    )
    return inventory


@transaction.atomic
def unrack_bottle(inventory, location=None, slot=None, user=None):
    inventory = models.Inventory.objects.select_for_update().get(pk=inventory.pk)
    if inventory.status not in (models.Inventory.INSTOCK, models.Inventory.SUPPLIED):
        raise InventoryTransitionError('Bottle cannot be unracked from its current status.')
    inventory.status = models.Inventory.UNRACKED
    inventory.last_actioned = timezone.now()
    inventory.last_actioned_by = user
    inventory.save(update_fields=['status', 'last_actioned', 'last_actioned_by'])
    if location is not None and slot in (1, 2):
        location = models.Location.objects.select_for_update().get(pk=location.pk)
        inventory_field = 'inventory' if slot == 1 else 'inventory2'
        setattr(location, inventory_field, None)
        location.save(update_fields=[inventory_field])
        models.InventoryLocation.objects.filter(inventory=inventory).delete()
    return inventory


@transaction.atomic
def return_supplied_bottle(inventory, destination, user=None):
    inventory = models.Inventory.objects.select_for_update().get(pk=inventory.pk)
    if inventory.status != models.Inventory.SUPPLIED:
        raise InventoryTransitionError('Bottle cannot be returned from its current status.')

    request_inventory = models.RequestInventory.objects.filter(
        request=inventory.request,
        inventory=inventory,
    ).select_related('location__rack').first()

    if destination == 'original':
        location = None
        slot_field = None
        if request_inventory and request_inventory.location_id:
            location = models.Location.objects.select_for_update().select_related('rack').get(
                pk=request_inventory.location_id,
            )
            if location.active and location.rack.active:
                if location.inventory_id is None:
                    slot_field = 'inventory'
                elif location.capacity == 2 and location.inventory2_id is None:
                    slot_field = 'inventory2'
        if location is None or slot_field is None:
            destination = 'unracked'

    inventory.last_actioned = timezone.now()
    inventory.last_actioned_by = user
    if destination == 'original':
        inventory.status = models.Inventory.INSTOCK
        inventory.request = None
        inventory.save(update_fields=['status', 'request', 'last_actioned', 'last_actioned_by'])
        setattr(location, slot_field, inventory)
        location.save(update_fields=[slot_field])
        models.InventoryLocation.objects.get_or_create(
            cellar=inventory.cellar or location.rack.cellar,
            location=location,
            inventory=inventory,
        )
    else:
        inventory.status = models.Inventory.UNRACKED
        inventory.request = None
        inventory.save(update_fields=['status', 'request', 'last_actioned', 'last_actioned_by'])
        models.InventoryLocation.objects.filter(inventory=inventory).delete()
    return inventory, destination
