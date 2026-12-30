# Application generation

A blueprint states what an application does:

| Field | Values |
|---|---|
| `commerce` | none, variant pricing, tier pricing (catalogue, stock, cart, checkout, orders) |
| `booking` | none, reservation, job workflow, rental workflow |
| `documents` | yes or no |
| `extras` | any of settings, activity, notifications, reports |
| `seed` | names, data and layout only |

`booking` or `commerce` must be present. Jobs and rentals include booking, because the runtime opens them
from a reservation. With the one banking blueprint there are 353 distinct configurations: about 35 days at
10 a day. The first 22 after banking differ in core behaviour; later ones differ in optional modules.

The fingerprint ignores the seed, so two applications that differ only in names are one application and the
second is never generated.

To compose by hand, without building or running anything (factory checkout):

    echo '{"family":"planned","commerce":"variant","booking":"job","documents":true,"extras":["reports"],"seed":7}' > b.json
    python3 scripts/generate_app.py --blueprint b.json --out /tmp/lab

Banking composes only as Northgate: `{"family":"banking"}`.

## Quality gate
Banking: `check_portal.py` (functional and axe). Others: `check_generated.py`, which runs the planned
functional check and axe at two widths. Any functional failure or axe violation fails the application.
