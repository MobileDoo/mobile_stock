{
    'name': 'Mobile Inventory',
    'version': '20.0.1.4.0',
    'summary': 'Barcode scanning in the MobileDoo app: product lookup, receipts/deliveries, inventory counts, labels',
    'category': 'Inventory/Inventory',
    'author': 'MobileDoo',
    'license': 'LGPL-3',
    'website': 'https://mobiledoo.pages.dev/',
    'images': ['static/description/banner.png'],
    'depends': ['mobile_connector', 'stock'],
    'data': [
        'security/ir.access.csv',
        'data/label_templates.xml',
        'views/mobile_label_views.xml',
        'views/mobile_product_code_views.xml',
    ],
    'installable': True,
    'auto_install': True,
}
