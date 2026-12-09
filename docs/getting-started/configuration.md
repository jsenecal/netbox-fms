# Configuration

NetBox FMS works out of the box with no required configuration. This page
covers the optional settings, the permission model, optional integration
points, and the runtime side effects of installing the plugin.

## Plugin settings

No entry in `PLUGINS_CONFIG` is required. The path analysis settings below
all have defaults:

```python
PLUGINS_CONFIG = {
    "netbox_fms": {
        "path_analysis_window_seconds": 30,
        "path_reconcile_interval_minutes": 1440,
        "reroute_window_ratio": 0.2,
        "analysis_username": "netbox-fms",
    },
}
```

| Setting                           | Default | Meaning                                                                                                                                                |
| --------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `path_analysis_window_seconds`    | `30`    | Batching window: the first plant change schedules the `Fiber path analysis` job this many seconds later; changes inside the window join the same run. |
| `path_reconcile_interval_minutes` | `1440`  | How often the `Fiber path reconcile` system job rebuilds every fiber path from the plant (default: daily). Read when the worker starts.                |
| `reroute_window_ratio`            | `0.2`   | Reserved for the future re-route search (the share of a route's spans it may change). Nothing reads it yet.                                            |
| `analysis_username`               | `"netbox-fms"` | Username of the service user the analysis jobs and `reconcile_fiber_paths` log their changes as (broken assignments, `is_broken` flips) when the job has no user of its own. Created on first use as an inactive user with no usable password; a job run by a user is logged as that user. |

The plugin also reads the port label and port name template settings
described in [Port Label Templates](../user-guide/port-label-templates.md)
and [Port Naming](../user-guide/port-naming.md).

## What `ready()` does at startup

When NetBox loads the plugin, `NetBoxFMSConfig.ready()` performs four actions:

1. **Patches the cable-profile registry** to register custom 24, 48, 72, 96,
   144, 216, 288, and 432 strand profiles plus trunk profiles. NetBox does
   not yet expose a public API for plugin-defined cable profiles
   (see [netbox#21663](https://github.com/netbox-community/netbox/issues/21663)),
   so the registration uses a monkey-patch in `monkey_patches.py`.
2. **Connects signal handlers** that keep splice plan diffs fresh and block
   out-of-band edits to FMS-managed `PortMapping` rows. See
   [signals](../developer/architecture.md#signal-handlers).
3. **Connects the counter cache** for `FiberCableType` so list views can
   display the instance count without an extra query.
4. **Registers map layers** with `netbox-pathways`, if it is installed: see
   [netbox-pathways (map layers)](#netbox-pathways-map-layers). The integration
   is best-effort and silently skipped when `netbox-pathways` is not present.

None of these are configurable, but they are useful to know if you are
debugging plugin startup.

## Permissions

NetBox FMS uses Django's standard permission system. Every model exposes the
four CRUD permissions (`view`, `add`, `change`, `delete`); `SplicePlan` adds
one custom permission, `approve_spliceplan`, that gates the approval workflow.

### Cable types and instances

| Permission                                  | Description                                |
| ------------------------------------------- | ------------------------------------------ |
| `netbox_fms.{view,add,change,delete}_fibercabletype`         | Manage cable type blueprints               |
| `netbox_fms.{view,add,change,delete}_buffertubetemplate`     | Manage buffer tube templates               |
| `netbox_fms.{view,add,change,delete}_ribbontemplate`         | Manage ribbon templates                    |
| `netbox_fms.{view,add,change,delete}_cableelementtemplate`   | Manage non-fiber element templates         |
| `netbox_fms.{view,add,change,delete}_fibercable`             | Manage cable instances                     |
| `netbox_fms.{view,add,change,delete}_buffertube`             | Manage buffer tube instances (rare)        |
| `netbox_fms.{view,add,change,delete}_ribbon`                 | Manage ribbon instances (rare)             |
| `netbox_fms.{view,add,change,delete}_fiberstrand`            | Manage fiber strand instances (rare)      |
| `netbox_fms.{view,add,change,delete}_cableelement`           | Manage cable element instances (rare)      |

Most users do not need write access to the instance-level component models
(buffer tubes, ribbons, strands, cable elements). The plugin creates and
maintains them automatically when a `FiberCable` is saved.

### Splice planning

| Permission                                                 | Description                                                            |
| ---------------------------------------------------------- | ---------------------------------------------------------------------- |
| `netbox_fms.{view,add,change,delete}_spliceproject`        | Manage splice projects                                                 |
| `netbox_fms.{view,add,change,delete}_spliceplan`           | Manage splice plans                                                    |
| `netbox_fms.approve_spliceplan`                            | Approve, reject, reopen, or archive a non-draft plan                   |
| `netbox_fms.{view,add,change,delete}_spliceplanentry`      | Manage individual splice plan entries                                  |
| `netbox_fms.{view,add,change,delete}_closurecableentry`    | Manage gland labels for cables entering a closure                      |
| `netbox_fms.{view,add,change,delete}_trayprofile`          | Mark a `dcim.ModuleType` as a splice tray or express basket            |
| `netbox_fms.{view,add,change,delete}_tubeassignment`       | Assign buffer tubes to splice trays inside a closure                   |

The `change_spliceplan` permission lets a user submit a draft plan and make
edits, but it does not let them approve the plan once it is in
`pending_approval`. Reserve `approve_spliceplan` for leads, network engineers,
or anyone responsible for validating splice designs before they are applied.

### Fiber circuits

| Permission                                                | Description                              |
| --------------------------------------------------------- | ---------------------------------------- |
| `netbox_fms.{view,add,change,delete}_fibercircuit`        | Manage fiber circuits                    |
| `netbox_fms.{view,add,change,delete}_fibercircuitpath`    | Manage individual fiber circuit paths    |

Assigning fibers (the "Assign fibers" action, the circuit wizard and the
`assign` API action) needs `change_fibercircuit` on the circuit plus
`add_fibercircuitpath`; acknowledging a route needs `change_fibercircuit`
plus `change_fibercircuitpath`. Object-permission constraints are honored on
both the circuit and the assignments. Assignments are created only this way,
never by a plain add form or POST.

### Path analysis

| Permission                                                                      | Description                                         |
| ------------------------------------------------------------------------------- | --------------------------------------------------- |
| `netbox_fms.view_fiberstrandpath`, `view_pathanomaly`, `view_pathanalysisqueue` | Read-only analysis results: paths, anomalies, queue |

These objects are written only by the analysis jobs; no add, change or
delete permission applies to them.

### Operational metadata

| Permission                                              | Description                                  |
| ------------------------------------------------------- | -------------------------------------------- |
| `netbox_fms.{view,add,change,delete}_slackloop`         | Manage slack loop records                    |

### Assigning permissions

Permissions are assigned through standard NetBox flows. The most common
patterns are:

- **Admin > Users > Permissions** in the UI.
- **`/api/users/permissions/`** in the REST API.
- A constraint-based permission with an object filter (for example, restrict
  approval to plans owned by a specific tenant or located on closures inside a
  specific site group).

`approve_spliceplan` is enforced both by API view permissions and by model
`clean()` validation, so granting it via a constrained permission also
constrains the action.

## Optional integrations

### netbox-pathways (map layers)

If `netbox-pathways` 0.3.0 or later is installed (`pip install
netbox-fms[pathways]`), FMS automatically registers these map layers during
startup:

| Layer name                     | Group            | Geometry   | Source data                                                                 |
| ------------------------------ | ---------------- | ---------- | --------------------------------------------------------------------------- |
| `fms_splice_closures`          | Fiber Management | Point      | `dcim.Device` instances that have a `SplicePlan` or a `ClosureCableEntry`   |
| `fms_slack_loops`              | Fiber Management | Point      | `SlackLoop` instances                                                       |
| `fms_fault_segments_confirmed` | Fiber Faults     | LineString | Route segments holding an open fault with a confirmed location              |
| `fms_fault_segments_estimated` | Fiber Faults     | LineString | Route segments holding an open fault with an estimated location             |
| `fms_fault_closures`           | Fiber Faults     | Point      | `dcim.Device` instances that hold an open fault                             |

No configuration is needed; the registration is silently skipped if the
import of `netbox_pathways.registry` fails.

#### Where closures and slack loops are pinned

FMS has no geometry of its own and no foreign key to a pathways `Structure`.
The three point layers resolve their position through NetBox core objects, in
this order:

1. **Location.** If the closure (`Device.location`) or slack loop
   (`SlackLoop.location`) sits in a `dcim.Location`, and a pathways `Structure`
   is linked to that same Location, the object is pinned on the structure.
2. **Site.** Otherwise it falls back to the geometry netbox-pathways holds for
   its site, so every object at the site stacks on one point.

An object whose location and site both lack geometry is not drawn.

To pin a closure or a slack loop on the handhole, pole or cabinet that holds
it, model that structure as a `dcim.Location` under the site, set the
Location on the pathways `Structure`, and assign the same Location to the
closure device or the slack loop. Popups and the detail sidebar show the
location name.

### Cable profiles (NetBox core)

The plugin's cable profile registrations make NetBox's strand-level cable
trace work for high-count fiber. See
[Cable Profiles](../reference/cable-profiles.md) for the full list and the
upstream issue tracking the migration to a public API.

## Disabling features

There is currently no flag for disabling any of the runtime side effects.
If you need to skip the cable-profile patching (for example, while testing
upstream NetBox changes), the cleanest path is to remove `netbox_fms` from
`PLUGINS` for that environment.
