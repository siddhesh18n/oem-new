from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0030_product_breadth_product_child_category_name_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='store',
            name='shiprocket_pickup_location',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Exact registered pickup location name from Shiprocket.',
                max_length=100,
            ),
        ),
        migrations.AddField(
            model_name='order',
            name='payment_method',
            field=models.CharField(
                choices=[('prepaid', 'Prepaid'), ('cod', 'Cash on Delivery')],
                default='prepaid',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='order',
            name='courier_id',
            field=models.CharField(blank=True, default='', max_length=100),
        ),
        migrations.AddField(
            model_name='order',
            name='estimated_shipping_cost',
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                max_digits=10,
                null=True,
            ),
        ),
    ]
