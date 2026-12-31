# Mobile Inventory

![Odoo 19.0](https://img.shields.io/badge/Odoo-19.0-714B67) ![License LGPL-3](https://img.shields.io/badge/license-LGPL--3-blue) ![Version 19.0.1.4.0](https://img.shields.io/badge/version-19.0.1.4.0-informational)

> Barcode scanning in the MobileDoo app: product lookup, receipts/deliveries, inventory counts, labels.

Odoo 19 addon of [MobileDoo](https://github.com/MobileDoo) (`mobile_stock`).

## Overview

Warehouse work on a phone: scan to look up a product, receive and deliver against the real transfers, and count inventory, with lot
and serial-number handling. The camera is the scanner; nothing is re-implemented beside Odoo, so reservations, backorders and
validation rules are Odoo's own.

## Features

- **Barcode lookup** resolving a scanned code, in order: product barcode, packaging barcode (adds the packaging quantity),
  internal reference, lot / serial number, transfer reference, location barcode or name. Shows on-hand quantity by location and by lot.
- **Receipts, deliveries and internal transfers**: scan to add one unit (or one packaging) to the line of that product, set quantities
  by hand, then validate with Odoo's real `button_validate`. A shortfall opens Odoo's backorder wizard, as on the web.
- **Lots and serial numbers**: scanning a lot label adds one unit of *that* lot; each lot is a move line; serial numbers are one
  unit each and unique within the transfer. A lot name unknown to Odoo is accepted only when the operation type may create lots.
  Compatible with OCA `stock_picking_auto_create_lot` (lot optional, created at validation) and with OCA `stock_barcodes` (the
  scanned quantity is mirrored to its `qty_picked`).
- **Inventory count** written to `stock.quant` in inventory mode: the count waits in *Inventory > Physical Inventory* until applied;
  inventory administrators can apply it immediately.
- **Counting a whole shelf**: scan the shelf label, then the goods one after another; counting goes on without network. Before anything
  is written the app shows what differs from Odoo and what was not scanned (never set to 0 without being told to). Goods that moved
  while counting are asked again, the rest is saved. Goods in packages or of other owners are reported and left alone.
- **Hands-free receiving**: the phone on a stand, goods pass under the camera, a sound tells what each scan did. Count one by one, or scan
  and type the quantity. The phone counts by itself and sends in the background: no waiting, no double counting, two people can work on
  one receipt. Unknown supplier codes are assigned to a product on the phone; an inventory administrator confirms them in *Inventory >
  Configuration > Additional Codes*. Supplier references of the vendor pricelist are recognised.
- **Labels** for products, lots / serial numbers and locations, printed from the phone: Odoo draws the label from a template (size, 1 to 4
  per row, QR / Code 128 / EAN-13, text lines, with a preview), the phone sends it to a ZPL printer on the warehouse network. Products
  without a barcode can get an internal one. Templates and printers: *Inventory > Configuration > Mobile Labels*.
  Japanese, Korean and Chinese use the Noto CJK fonts installed with Odoo; for Thai and other scripts install a font on the server
  (e.g. `fonts-noto-core`).
- Summary of open and ready transfers per type, pending counts, and management cards `stock_late_deliveries` and
  `stock_receipts_today`.

## Requirements

| | |
|---|---|
| Odoo | 19.0 (Community or Enterprise) |
| Odoo modules | `stock` |
| MobileDoo addons | [`mobile_connector`](https://github.com/MobileDoo/mobile_connector/tree/19.0) (same branch) |
| Client | the [MobileDoo](https://github.com/MobileDoo) app for Android and iPhone |

This branch targets **Odoo 19** only; use the branch of your Odoo version.

## Installation

```bash
git clone --branch 19.0 https://github.com/MobileDoo/mobile_stock.git
git clone --branch 19.0 https://github.com/MobileDoo/mobile_connector.git
# add the cloned folders to addons_path in odoo.conf, then:
odoo -d <database> -i mobile_stock --stop-after-init
```

The addon is the `mobile_stock/` folder at the root of the repository, so the repository folder itself can go on `addons_path`.

`auto_install` is set: Odoo installs `mobile_stock` by itself as soon as all its dependencies are installed, so putting the folders on `addons_path` and updating the Apps list is enough.

To upgrade after pulling a newer version: `odoo -d <database> -u mobile_stock --stop-after-init`.

### Full installation guide

Step by step, from the modules to the phones: server configuration, rights, home screens per role, push notifications and an acceptance checklist. [Installation guide](https://mobiledoo.pages.dev/install/) ([PDF](https://mobiledoo.pages.dev/install/MobileDoo-00-Installation-Guide.pdf)), also in Vietnamese: [Hướng dẫn cài đặt](https://mobiledoo.pages.dev/install/vi/).

### User guide

How each person uses the app day to day, one chapter per role (employees, managers, salespeople, warehouse, drivers, field service, factory). For `mobile_stock`, read chapter **3.5 Warehouse keepers and staff**: [User guide](https://mobiledoo.pages.dev/guide/#s3-5) ([PDF](https://mobiledoo.pages.dev/guide/MobileDoo-User-Guide.pdf)), also in Vietnamese: [Hướng dẫn sử dụng](https://mobiledoo.pages.dev/guide/vi/) ([PDF](https://mobiledoo.pages.dev/guide/MobileDoo-Huong-dan-su-dung.pdf)).

### Video guides

Short videos of the web and the mobile app, with English and Vietnamese subtitles, in the YouTube playlist [MobileDoo User guide](https://www.youtube.com/watch?v=KxSjWSjO9VM&list=PLKy9BYKGzR5w).

## Get the app and the guides

| Android | iPhone | Video guides | User guide |
|---|---|---|---|
| ![QR code of MobileDoo on Google Play](mobile_stock/static/description/google-play-qr.png) | ![QR code of MobileDoo on the App Store](mobile_stock/static/description/app-store-qr.png) | ![QR code of the video guides on YouTube](mobile_stock/static/description/youtube-qr.png) | ![QR code of the MobileDoo user guide](mobile_stock/static/description/user-guide-qr.png) |
| [MobileDoo on Google Play](https://play.google.com/store/apps/details?id=com.mobiledoo&hl=en) | [MobileDoo on the App Store](https://apps.apple.com/app/id6825443302) | [Playlist on YouTube](https://www.youtube.com/watch?v=KxSjWSjO9VM&list=PLKy9BYKGzR5w) | [User guide](https://mobiledoo.pages.dev/guide/) |

Scan a code with the camera of the phone, or open its link.

Open the app, scan the QR code of *Settings › Mobile* in Odoo (or type the server address) and sign in with your Odoo account.

## How it works

| Endpoint | Request | Response |
|---|---|---|
| `/stock/summary` | `{}` | Open / ready transfers per type, pending counts, default location, `version` |
| `/stock/lookup` | `{"code"}` | `{"type": "product" \| "picking" \| "location" \| "none", ...}` with stock by location |
| `/stock/locations` | `{}` | Internal locations `[{id, name, barcode}]` |
| `/stock/picking/get` | `{"id"}` | Transfer with lines (`demand`, counted `quantity`, `picked`) |
| `/stock/picking/scan` | `{"id", "code"}` | Transfer after adding one unit (or packaging quantity) |
| `/stock/picking/set_quantity` | `{"id", "move_id", "quantity"}` | Transfer after setting the quantity |
| `/stock/picking/set_lot` | `{"id", "move_id", "lot", "quantity"}` | Quantity of one lot / serial (`0` removes it) |
| `/stock/lots` | `{"product_id", "location_id"?}` | Lots in stock, most stock first |
| `/stock/count` | `{"product_id", "location_id"?, "quantity", "apply"?, "lot"?}` | `{applied, action, product, location, lot}` |
| `/stock/count/shelf` | `{"location_id"}` | Stock lines exactly at a location, with the codes of each product |
| `/stock/count/find` | `{"location_id", "code"}` | A code that is not on that list, with its stock on that shelf |
| `/stock/count/save` | `{"location_id", "lines", "apply"?}` | `{saved, applied, changed, failed}`: each line on its own |
| `/stock/receive/open` | `{"picking_id"}` | A receipt with its lines, its products and every code of them |
| `/stock/receive/save` | `{"picking_id", "batch", "lines"}` | What was counted since the last time; the same `batch` counts once |
| `/stock/receive/assign` | `{"picking_id", "code", "product_id", "quantity"}` | An unknown code gets its product: `{code, quantity, confirmed}` |
| `/stock/label/options` | `{"model", "id"}` | Templates and printers for a product, lot or location; whether it has a code |
| `/stock/label/preview` | `{"model", "id", "template_id", "printer_id"?}` | Picture of the label (PNG) |
| `/stock/label/print` | `{"model", "id", "template_id", "printer_id", "copies"}` | ZPL and the printer's address: the phone sends it |
| `/stock/label/create_code` | `{"product_id"}` | New internal EAN-13 of a product without a barcode |

Transfer lists and buttons go through the record service `picking` (scopes `receipts`, `deliveries`, `internal`, domain on
`stock.picking`). Change keys: `stock.summary` and the watched `stock.picking` record.

If a tracked product is scanned by its product barcode, nothing is added and the transfer returns `lot_needed_move_id` so the app asks
for the lot. The first lot entered on the phone replaces the lots Odoo had reserved (`suggested_lots` held the previous suggestion).

### Capabilities

| Capability | Granted when |
|---|---|
| `view` | member of `stock.group_stock_user`: lookup, transfers |
| `count` | same group: save counts |
| `shelf` | same group: count a whole shelf |
| `receive` | same group: hands-free receiving |
| `label` | member of `stock.group_stock_user`: print labels |
| `apply` | member of `stock.group_stock_manager`: apply a count immediately (also unlocks the management overview) |

## Security

No groups of its own. Label templates and printers: read by inventory users, managed by inventory administrators. Everything else runs as the signed-in user, so stock rules, multi-company and warehouse restrictions of Odoo
apply to lookups, transfers and counts. Counts by non-managers only create inventory-mode quants awaiting approval.

## Extending

`mobile.picking.service` (list scopes and buttons of transfers) and `mobile.stock.service` (lookup, scan, counts) can be inherited to
change what a scan resolves to, add scopes, or hide buttons. The scan logic lives in small `_find`, `_scan_picking`, `_scan_lot`
methods so a customer module can add its own code type.

## Contributing

Issues and pull requests are welcome. Open pull requests against the branch of the Odoo version you are fixing (this one is `19.0`) and
keep the change inside the `mobile_stock/` folder.

These repositories are published from MobileDoo's development repository, which remains the source of truth. A merged pull request is
taken back there, and the branches of the other Odoo versions are updated by the maintainers, so a fix is usually welcome even if you can
only test it on one version. `README.md` and `LICENSE` are generated at each release; changes to them are not carried back.

## License

LGPL-3: see [LICENSE](LICENSE).
