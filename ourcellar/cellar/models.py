from django.utils import timezone
from django.db import models
from django.contrib.auth.models import User,Group
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.urls import reverse_lazy

app_name='cellar'

class Cellar(models.Model):
    name =  models.CharField(max_length=200)
    description =  models.CharField(blank=True, max_length=200, null=True)
    cellar_group = models.ForeignKey(Group, on_delete=models.CASCADE, blank=True, null=True, related_name='cellar_group')
    owner = models.ForeignKey(User, on_delete=models.CASCADE, blank=True, null=True, related_name='cellar_owner')
    active = models.BooleanField(default=True)
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        role = Group.objects.filter(name='Cellar_Admin')[0]
        CellarUser.objects.update_or_create(cellar=self,user=self.owner,role=role)
    def __str__(self):
        return self.name
    def get_absolute_url(self):
        target = reverse_lazy('cellar:cellar-update',args=str(self.id))
        return target
       
class CellarUser(models.Model):
    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='cellaruser_cellar')
    user   = models.ForeignKey(User, on_delete=models.CASCADE, related_name='cellaruser_user')
    role   = models.ForeignKey(Group, on_delete=models.CASCADE, related_name='cellaruser_role')
    active = models.BooleanField(default=True)
    class Meta:
        unique_together = ('cellar', 'user')
    def __str__(self):
        return self.user.username
    def get_absolute_url(self):
        target = reverse_lazy('cellar:cellaruser-update',args=str(self.id))
        return target
    
class Rack(models.Model):
    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='rack_cellar', null=True)
    name =  models.CharField(max_length=200,unique=True)
    description =  models.CharField(blank=True,null=True, max_length=200)
    active = models.BooleanField(default=True)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        Location.objects.update_or_create(rack=self,row=1,column=1,active=True)
    def __str__(self):
        return self.name
    class Meta:
        unique_together = ('cellar', 'name')
    def get_absolute_url(self):
        target = reverse_lazy('cellar:rack-update',args=str(self.id))
        return target


class RackWLEDSettings(models.Model):
    rack = models.OneToOneField(Rack, on_delete=models.CASCADE, related_name='wled_settings')
    enabled = models.BooleanField(default=False)
    address = models.GenericIPAddressField(protocol='IPv4')
    x_segment = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(255)])
    y_segment = models.PositiveSmallIntegerField(default=1, validators=[MaxValueValidator(255)])
    x_start = models.PositiveSmallIntegerField(default=0)
    y_start = models.PositiveSmallIntegerField(default=0)
    x_step = models.SmallIntegerField(default=20)
    y_step = models.SmallIntegerField(default=20)
    leds_per_cell = models.PositiveSmallIntegerField(
        default=20,
        validators=[MinValueValidator(1), MaxValueValidator(500)],
        help_text='LEDs to illuminate on each axis for a cell. 20 LEDs is 10 cm at 200 LEDs/m.',
    )
    brightness = models.PositiveSmallIntegerField(default=64, validators=[MinValueValidator(1), MaxValueValidator(255)])


class Style(models.Model):
    name = models.CharField(max_length=200,unique=True)
    description = models.CharField(max_length=200,blank=True, null=True)
    colour = models.CharField(max_length=7, default="#ffffff")
    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='style_cellar', blank=True, null=True)
    active = models.BooleanField(default=True)
 
    def __str__(self):
        return self.name
    def get_absolute_url(self):
        return reverse_lazy('cellar:style-update', kwargs={'pk': self.pk})


class CountryStateRegion(models.Model):
    country = models.CharField(max_length=100)
    state   = models.CharField(max_length=100)
    region  = models.CharField(max_length=100)
    cellar  = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='csr_cellar', blank=True, null=True)
    active = models.BooleanField(default=True)
    class Meta:
        unique_together = ('cellar', 'country', 'state', 'region')
  
    def __str__(self):
        return self.country+', '+ self.state+', '+ self.region
    def get_absolute_url(self):
        target = reverse_lazy('cellar:csr-update', kwargs={'pk': self.pk})
        return target


class Product(models.Model):

    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='product_cellar')
    name   =  models.CharField(max_length=200)
    year   =  models.CharField(default='2020', max_length=10)
    barcode = models.CharField(max_length=32, blank=True, validators=[RegexValidator(r'^[0-9]+$', 'Enter barcode digits only.')])
    bottle_volume_ml = models.PositiveIntegerField(blank=True, null=True, verbose_name='Bottle size (ml)', validators=[MinValueValidator(1), MaxValueValidator(30000)])
    style  = models.ForeignKey(Style, on_delete=models.CASCADE, related_name='product_style')
    vinyard = models.CharField(blank=True, max_length=200)
    csr = models.ForeignKey(CountryStateRegion, blank=True, null=True, on_delete=models.CASCADE, related_name='product_csr', verbose_name='Region')
    current_value = models.DecimalField(blank=True, default=0, max_digits=6, decimal_places=2)
    producer_url = models.URLField(blank=True, max_length=200,verbose_name='Web Page')
    drinking_window = models.CharField(blank=True, max_length=200)
    drinking_window_start = models.PositiveIntegerField(blank=True, null=True, validators=[MinValueValidator(1000), MaxValueValidator(9999)])
    drinking_window_end = models.PositiveIntegerField(blank=True, null=True, validators=[MinValueValidator(1000), MaxValueValidator(9999)])
    drinking_window_source = models.TextField(blank=True)
    cellaring_notes = models.TextField(blank=True)
    cellaring_notes_source = models.TextField(blank=True)
    sensory_notes = models.TextField(blank=True)
    sensory_notes_source = models.TextField(blank=True)
    serving_notes = models.TextField(blank=True)
    serving_notes_source = models.TextField(blank=True)
    ratings_notes = models.TextField(blank=True)
    ratings_notes_source = models.TextField(blank=True)
    pricing_notes = models.TextField(blank=True)
    pricing_notes_source = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    class Meta:
        unique_together = ('cellar','name', 'year',)
    
    def get_absolute_url(self):
        target = reverse_lazy('cellar:product-update', args=[self.id])
        return target
       
    def get_display_name(self):
        return "Products"        
    def __str__(self):
        return self.name + '-' + str(self.year)


class ProductLabelImage(models.Model):
    FRONT = 'front'
    FRONT_LEFT = 'front_left'
    FRONT_RIGHT = 'front_right'
    BACK = 'back'
    BACK_LEFT = 'back_left'
    BACK_RIGHT = 'back_right'
    SIDE_CHOICES = (
        (FRONT, 'Front'),
        (FRONT_LEFT, 'Front left 30 degrees'),
        (FRONT_RIGHT, 'Front right 30 degrees'),
        (BACK, 'Back'),
        (BACK_LEFT, 'Back left 30 degrees'),
        (BACK_RIGHT, 'Back right 30 degrees'),
    )

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='label_images')
    side = models.CharField(max_length=11, choices=SIDE_CHOICES)
    image = models.ImageField(upload_to='cellar/labels/%Y/%m/')
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    uploaded_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['product', 'side'], name='product_unique_label_side'),
        ]
        ordering = ['side', '-uploaded_at']


class Purchase(models.Model):
    def valid_volume(original_value, value,pk):
        unracked = 0
        if pk:
            unracked = Inventory.objects.filter(status='U',purchase_id=pk).count()
        #processed = Inventory.objects.filter(status__in=('R','S'),purchase_id=self.id).count()
        remove = original_value - value
        if remove > unracked:
            raise ValidationError('Only unracked products can be removed from this purchase')
        return value

    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE,  related_name='purchase_cellar')
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='purchase_product')
    purchase_price = models.DecimalField(blank=True, null=True, max_digits=6, decimal_places=2, validators=[MinValueValidator(0)])
    purchased_by = models.CharField(blank=True, null=True, max_length=200)
    purchased_on = models.DateTimeField(blank=True, null=True,default=timezone.now)
    volume = models.PositiveIntegerField(blank=True, null=True, validators=[MinValueValidator(0)])
    active = models.BooleanField(default=True)

    def get_absolute_url(self):
        return reverse_lazy('cellar:purchse-update', kwargs={'pk': self.pk})

    def get_display_name(self):
        return "Purchases"       
    def __str__(self):
        return self.product.name+'-'+ str(self.product.year) +':'+self.purchased_on.strftime("%d/%m/%Y, %H:%M:%S")
    
    __original_volume = 0
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.volume:
            self.__original_volume = self.volume

    def save(self, **kwargs):
        #check if purchase volume has changed
        #remove unracked inventory if volume reduced
        #check available stock
        super().save(**kwargs)  # Call the "real" save() method.
 
        if self.__original_volume > getattr(self, 'volume'):
            remove = self.__original_volume - getattr(self, 'volume')
            to_delete = list(Inventory.objects.filter(status='U', purchase=self).order_by('pk')[:remove])
            for inventory in to_delete:
                inventory.status = Inventory.DELETED
            Inventory.objects.bulk_update(to_delete, ['status'])
        if self.__original_volume < getattr(self, 'volume'):
            add = getattr(self, 'volume') - self.__original_volume
            Inventory.objects.bulk_create([
                Inventory(
                    cellar=self.cellar,
                    product=self.product,
                    status=Inventory.UNRACKED,
                    purchase=self,
                )
                for _ in range(add)
            ])
 

class Request(models.Model):
    cellar = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='request_cellar', null=True)
    requested_on = models.DateTimeField(default=timezone.now)
    required_on = models.DateTimeField(default=timezone.now)
    active = models.BooleanField(default=True)
    def get_absolute_url(self):
        target = reverse_lazy('cellar:request',args=str(self.id))
        return target

    def __str__(self):
        return str(self.id)    


class Inventory(models.Model):

    INSTOCK  = "I" # Availble racked ready to be selected
    UNRACKED = "U" # stock that has not been racked
    RESERVED = "R" # stock that has been requested but not supplied
    DECLINED = "D"  # when a requested item is rejected
    SUPPLIED = "S" # inventory satisfying a request
    RETURNED = "E" # inventory returned, new Unracked record created
    DELETED  = "X" # Purchase deleted
    STATUS_CHOICES = [
        (INSTOCK,  "In Stock"),
        (UNRACKED, "Unracked"),
        (RESERVED, "Reserved"),
        (DECLINED, "Declined"),
        (SUPPLIED, "Supplied"),
        (RETURNED, "Returned"),
        (DELETED,  "Deleted"),
    ]

    cellar           = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='inventory_cellar', null=True)
    product          = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='inventory_product')
    status           = models.CharField(max_length=1, default=UNRACKED, choices=STATUS_CHOICES)
    purchase         = models.ForeignKey(Purchase, on_delete=models.CASCADE, blank=True, null=True, related_name='inventory_purchase')
    request          = models.ForeignKey(Request, on_delete=models.SET_NULL, blank=True, null=True, related_name='inventory_request')
    last_actioned    = models.DateTimeField(default=timezone.now) #data of last action
    last_actioned_by = models.ForeignKey(User, on_delete=models.SET_NULL, blank=True, null=True, related_name='inventory_actioned_by')

    class Meta:
        indexes = [
            models.Index(fields=['cellar', 'status'], name='inventory_cellar_status_idx'),
            models.Index(fields=['product', 'status'], name='inventory_product_status_idx'),
            models.Index(fields=['purchase', 'status'], name='inventory_purchase_status_idx'),
            models.Index(fields=['request', 'status'], name='inventory_request_status_idx'),
        ]


class Location(models.Model): 
    rack      = models.ForeignKey(Rack, on_delete=models.CASCADE)
    row       = models.IntegerField()
    column    = models.IntegerField()
    active    = models.BooleanField(default=True)
    capacity  = models.PositiveSmallIntegerField(default=2, choices=((1, 'One bottle'), (2, 'Two bottles')))
    inventory = models.ForeignKey(Inventory, blank=True, null=True, on_delete=models.SET_NULL, related_name='location_inventory')
    inventory2 = models.ForeignKey(Inventory, blank=True, null=True, on_delete=models.SET_NULL, related_name='location_inventory2')

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(capacity__in=(1, 2)), name='location_valid_capacity'),
            models.CheckConstraint(condition=models.Q(capacity=2) | models.Q(inventory2__isnull=True), name='location_second_slot_within_capacity'),
            models.CheckConstraint(condition=~models.Q(inventory=models.F('inventory2')), name='location_slots_hold_distinct_inventory'),
            models.UniqueConstraint(fields=['inventory'], name='location_unique_inventory_slot'),
            models.UniqueConstraint(fields=['inventory2'], name='location_unique_inventory2_slot'),
        ]
        indexes = [
            models.Index(fields=['rack', 'row', 'column'], name='location_rack_row_col_idx'),
        ]

    @property
    def inventories(self):
        return (self.inventory, self.inventory2)[:self.capacity]


class RequestInventory(models.Model):
    request   = models.ForeignKey(Request,  on_delete=models.CASCADE, related_name='cart_request', null=True)
    location  = models.ForeignKey(Location,  on_delete=models.CASCADE, related_name='cart_location', null=True)
    inventory = models.ForeignKey(Inventory, on_delete=models.CASCADE, related_name='cart_inventory', null=True)


class InventoryLocation(models.Model):
    cellar    = models.ForeignKey(Cellar, on_delete=models.CASCADE, related_name='location_cellar', null=True)
    location  = models.ForeignKey(Location,  on_delete=models.CASCADE, related_name='inventory_location', null=True)
    inventory = models.ForeignKey(Inventory, on_delete=models.CASCADE, related_name='location_inv', null=True)


