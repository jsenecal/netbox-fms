# NetBox FMS -- Fiber Management System

> **Under active development -- alpha.** netbox-fms is pre-1.0 and changing fast. Models, migrations, REST endpoints, and configuration keys may break between releases without deprecation cycles. Pin an exact version in production, expect to read the [CHANGELOG](CHANGELOG.md) before every upgrade, and back up your database before running migrations. Issue reports and PRs are very welcome.

> A [NetBox](https://github.com/netbox-community/netbox) plugin for fiber cable management, splice planning, and circuit provisioning.

[![PyPI](https://img.shields.io/pypi/v/netbox-fms.svg)](https://pypi.org/project/netbox-fms/)
[![Python](https://img.shields.io/pypi/pyversions/netbox-fms.svg)](https://pypi.org/project/netbox-fms/)
[![NetBox](https://img.shields.io/badge/NetBox-4.7%2B-success.svg)](https://github.com/netbox-community/netbox)
[![CI](https://github.com/jsenecal/netbox-fms/actions/workflows/ci.yml/badge.svg)](https://github.com/jsenecal/netbox-fms/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/jsenecal/netbox-fms/branch/main/graph/badge.svg)](https://codecov.io/gh/jsenecal/netbox-fms)
[![Documentation](https://img.shields.io/badge/docs-jsenecal.github.io-blue)](https://jsenecal.github.io/netbox-fms/)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL%203.0-blue.svg)](LICENSE)

Define fiber cable construction as reusable blueprints, auto-instantiate components on cable creation, plan splices with diff computation and draw.io export, and assign analyzed fiber paths to end-to-end fiber circuits -- all within NetBox's native UI and API.

## Features

- **Cable type blueprints with auto-instantiation** -- Define fiber cable construction once as a FiberCableType, then create instances that automatically populate buffer tubes, ribbons, strands, and cable elements following NetBox's Device/DeviceType pattern.
- **Four construction cases** -- Loose tube, ribbon-in-tube, central-core ribbon, and tight buffer cable designs with full template-driven instantiation.
- **EIA/TIA-598, ABNT NBR 14771, DIN IEC 60304, and France Telecom color schemes** -- Each FiberCableType selects the strand color standard applied when instances are created; tube and ribbon template color pickers follow the selected standard.
- **Fiber path analysis** -- Every fiber path is derived from the plant by a background analysis (networkx loader and walker), stored once with its end classification, completeness and route key, and kept current by a change queue and a nightly reconcile. Odd shapes are quarantined as anomalies, not guessed at.
- **Circuit assignment** -- Circuits assign analyzed paths through one picker (wizard, "Assign fibers" action, `assign` API) that groups paths by route and ranks them by tube contiguity. A path that changes under a circuit marks it broken until the route is acknowledged or an approved change authorized it, shows which hops changed on the circuit page, and raises a banner on the cables, strands and devices of its route; every object on an assigned path is deletion-protected.
- **Per-wavelength loss budgeting** -- Attach manufacturer max-attenuation specs (dB/km) to each FiberCableType at any wavelength. `FiberCircuitPath.calculated_loss_db` sums per-wavelength losses over the strands of the assigned path from spec values and each cable's `glass_length`.
- **Splice planning** -- Map strand-to-strand connections in splice closures, compute diffs against live state, and export diagrams to draw.io for field crews.
- **Provider span awareness** -- The analysis crosses core Circuits cabled inline (leased dark fiber through a provider meet-me room) as opaque hops; each fiber circuit tracks the provider circuits its assigned paths ride, with provider/circuit impact filters and deletion protection.
- **Device fiber overview** -- Per-device fiber connection view, splice closure management with tray and group organization.
- **Slack loop tracking** -- Record slack loop locations and storage methods at splice closures, with insert-into-closure workflows.
- **Fiber faults** -- Report faults on whole cables or specific strands; open faults flag affected paths as defective and break the circuits riding them until the fault is resolved. Faults can be located at a closure or at a distance along the cable (picked, or estimated from a jacket mark or OTDR shot), shown on the pathways map, and cables with open faults rank last in the circuit picker.
- **Port label templates** -- FMS-provisioned FrontPorts and RearPorts carry human-readable labels (cable, tube, ribbon, strand color, absolute fiber number) rendered from sandboxed Jinja2 templates, customizable plugin-wide through `PLUGINS_CONFIG` and refreshed automatically when the cable is relabeled.
- **Port name templates** -- Optional `front_port_name_template` / `rear_port_name_template` settings render write-once port names with the same token set; a rendered set that would not fit the dcim column or would not be unique on the device falls back to the pk-based grammar with a warning, so a cable end is never half-named.
- **Full REST API and GraphQL** -- All models exposed via NetBox's standard API framework; every GraphQL list field takes NetBox-style `filters`.

## Compatibility

| Plugin version     | NetBox version | Python    |
|--------------------|----------------|-----------|
| 0.8.x (unreleased) | 4.7            | 3.12-3.14 |
| 0.3.x-0.7.x        | 4.5-4.7        | 3.12-3.14 |

## Installation

```bash
pip install netbox-fms
```

In your NetBox `configuration.py`:

```python
PLUGINS = [
    "netbox_fms",
]
```

Run migrations, collect static files and restart NetBox:

```bash
cd /opt/netbox/netbox
python manage.py migrate
python manage.py collectstatic --no-input
sudo systemctl restart netbox netbox-rq
```

## Configuration

`netbox-fms` has no required `PLUGINS_CONFIG` entries. See [Configuration](https://jsenecal.github.io/netbox-fms/getting-started/configuration/) for optional settings.

## Documentation

Full documentation: **[jsenecal.github.io/netbox-fms](https://jsenecal.github.io/netbox-fms/)**

- [Getting Started](https://jsenecal.github.io/netbox-fms/getting-started/installation/)
- [User Guide](https://jsenecal.github.io/netbox-fms/user-guide/concepts/)
- [Developer / Architecture](https://jsenecal.github.io/netbox-fms/developer/architecture/)
- [API Examples](https://jsenecal.github.io/netbox-fms/developer/api-examples/)
- [Contributing](https://jsenecal.github.io/netbox-fms/developer/contributing/)

## Related plugins

netbox-fms is part of a three-plugin set that models the full optical transport stack:

- **[netbox-pathways](https://github.com/jsenecal/netbox-pathways)** -- physical cable plant documentation with PostGIS. Models conduits, aerial spans, structures (poles, manholes, cabinets), and the geographic routes NetBox cables traverse. FMS describes *what is inside a fiber cable and how strands are spliced*; Pathways describes *where the cable physically runs*.
- **[netbox-wdm](https://github.com/jsenecal/netbox-wdm)** -- WDM (Wavelength Division Multiplexing) device management. Models ITU channel plans, ROADM mappings, and wavelength services that ride on top of the fiber circuits FMS provisions.

It also works with **[netbox-branching](https://github.com/netboxlabs/netbox-branching)**: plan plant changes in a branch and merge them. Path analysis and broken-circuit detection apply to main only; see [Working in Branches](https://jsenecal.github.io/netbox-fms/user-guide/branching/).

## Contributing

PRs welcome. Use conventional-commits PR titles (`feat:`, `fix:`, `chore:`, `docs:`, ...) -- release-drafter assembles release notes from them. Run `make setup` after cloning to install dev dependencies and the pre-commit hooks (including the AI-attribution-rejecting `commit-msg` hook).

For questions and discussion, join the **#netbox** channel on the [NetDev Community Slack](https://netdev.chat/).

## License

[GNU Affero General Public License v3.0](LICENSE).
