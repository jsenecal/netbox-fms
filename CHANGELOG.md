# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

**Upgrade note.** Migration 0043 only creates the empty via-cable index;
a fiber path reconcile run by the new version fills it. Until then patch
cords, jumpers and the ports behind them are as unprotected as before the
upgrade, while the assignments look healthy. After `migrate`, the plugin
enqueues one reconcile, on the migrate that applies 0043, when assignments exist; but
that job only fills the index when the worker that picks it up already runs
the new version. A worker left running during `migrate` (the usual order of
a NetBox upgrade, where the services are restarted last) still has the old
code loaded: its reconcile completes without filling anything, and the next
one is the scheduled run, up to `path_reconcile_interval_minutes` later. So
after restarting the services, unless you know the worker was stopped during
`migrate`, run:

```bash
python manage.py reconcile_fiber_paths
```

### Added

- France Telecom fiber color scheme -- `FiberCableType.color_scheme` now
  offers the French operator fiber sequence (Red, Blue, Green, Yellow,
  Violet, White, Orange, Grey, Brown, Black, Turquoise, Pink) alongside
  EIA/TIA-598, ABNT NBR 14771 and DIN IEC 60304. The default is unchanged.
  French micromodules use pale green instead of black at position 10; pick
  that tube color by hand from the "Other" group of the color picker.
  Fixes #245.

- The **Add Splice Closure** wizard has an optional **Tenant** field. The
  tenant is assigned to the created device before it is validated, so
  installations that make tenancy mandatory through NetBox custom validators
  can create closures from the wizard (#248).

- A broken fiber circuit raises a banner on the plant along its route: the
  fiber strands, their fiber cables and NetBox cables, and every device a
  strand lands on, a plain cable terminates on or the path ends on. The
  banner names and links each broken circuit the user may view. The route
  covers the path's current hops and the hops the circuit was assigned on,
  so plant that dropped out of a changed or lost path keeps the banner
  (#223).

- A broken fiber circuit shows what changed. The circuit page gets a **Route
  changes** panel listing, for each broken assignment, the broken reason and
  the hops it was assigned on against the hops of its path now, with added,
  removed and changed hops marked; the assignment page shows the same for
  its assignment, and the reason next to its status badge. Assigned hops
  whose strand, cable or provider circuit was since removed read "(deleted)",
  hops the user may not view read "Hidden", and the panel says when
  **Acknowledge route** will not clear an assignment (faulted or lost path)
  (#222).

### Changed

- **Insert into Splice Closure** on a slack loop works differently (#221).
  Upgrade notes:

    - The original cable record is kept as the A-side half and a new cable
      carries the B side. The cable used to be deleted and replaced by two new
      ones, which took its faults, slack loops and route with it. They now
      follow the half they lie on: other slack loops by their marks, open
      faults by their distance, mark or end closure (strands re-mapped,
      distance re-based), and netbox-pathways route segments by where the
      closure sits on the route. When the closure's location is not on
      exactly one segment boundary the form asks where the route is cut.
    - The loop is the cut: the A half ends at the loop's start mark and the B
      half begins at its end mark, and both get a length when the cable has a
      start mark. A loop whose marks lie outside the cable's marks is refused.
    - The splices between the halves are made live at once, and a new archived
      splice plan records them (express positions flagged). Entries are no
      longer added to a plan of the closure for a later apply. A closure with
      a draft, pending or approved plan is refused: import the live state into
      that plan or archive it first. A splice on ports outside any tray cannot
      be recorded and is counted in a warning.
    - The cable's strands must be linked to ports at both ends.
    - It needs permissions it did not check before: `change` on the fiber
      cable, `add` on cables, rear ports, front ports and fiber cables,
      `approve_spliceplan` (the splices bypass a plan review) and `delete` on
      the slack loop. Closure choices are limited to devices the user may
      change.

- A cable cut queues each device once for path analysis, with the new reason
  `repair`, instead of one queue row per saved cable, port and strand (#226).

- The fiber circuits guide documents how to be notified when a circuit breaks
  or clears: subscribing to the circuit, and example event rules that fire
  once per `is_broken` flip (#224). The plugin relies on NetBox's
  notifications rather than sending its own.

- D3 7.9.0 now ships with the plugin and is served from its static files
  instead of being loaded from the jsDelivr CDN with a floating `d3@7` tag. The
  fiber circuit path diagram and both splice editors work on a NetBox without
  internet access and under a `script-src 'self'` Content-Security-Policy. Run
  `manage.py collectstatic` after upgrading (#238).

- The `fms_splice_closures`, `fms_slack_loops` and `fms_fault_closures`
  netbox-pathways map layers now pin each object on the pathways `Structure`
  linked to its `dcim.Location`, and fall back to the site geometry when the
  object has no location or the location has no structure. Previously every
  closure and slack loop at a site stacked on the site centroid. Popups and
  the detail sidebar now show the location. Requires netbox-pathways 0.3.0 or
  later (#100).

- Assignment tables (the **Fiber Circuits** tab of a cable and the
  assignment list) show a **Healthy** / **Broken** / **Inactive** status
  badge, with the broken reason as tooltip, in place of the plain "Broken"
  tick. The column header changes from "Broken" to "Status" (the column key
  stays `is_broken`), and table exports carry the text Healthy / Broken /
  Inactive in place of a boolean (#223).

- Applying a splice plan that would delete a splice jumper or patch cord of
  an active assignment is refused (HTTP 409 from the `apply` action, an error
  message on the closure Pending Work tab) and nothing is applied. This
  includes a live splice the plan merely leaves out, which used to be removed
  without a check.

- The refusal to delete a port mapping of an assigned route names the port
  being deleted and its device ("rear port RP1 on Panel B") instead of a
  front port id. Deleting the mapping itself is refused as "the port mapping
  of front port ...".

### Fixed

- The fault layers on the netbox-pathways map, and placing a fault along a
  pathway that has no recorded length, failed with a server error on
  netbox-pathways builds that keep the pathway's drawn line on `geometry`
  (the field moved from `path` when pathway types became one tree-backed
  model). fms now reads whichever field the installed netbox-pathways uses.

- Assigning paths, linking cables and other multi-step operations work inside a
  netbox-branching branch and roll back completely when they fail there. (#274)

- Strands, cable elements, port names and labels, cable profiles, connector
  numbers and splice plan entries written in bulk are recorded in the change
  log, so a netbox-branching merge carries them to main. (#275)

- Merging or syncing a netbox-branching branch no longer fails on FMS-managed
  port mappings or on deleted plant that carries a circuit, and route change
  authorizations are merged with the branch. Merge open branches before
  upgrading. (#276)

- Deleting plant inside a netbox-branching branch no longer empties main's
  fiber path index. Path analysis and broken-circuit detection apply to main
  only, circuit protection follows the assignments of the branch, and a merge
  or revert schedules a full reconcile. (#273)

- Splice plan diffs are refreshed after a netbox-branching merge or revert.
  (#277)

- A fault's location mark is checked against the cable's sheath marks only
  when the mark is new or changed. A fault whose mark fell outside marks that
  were shortened later could no longer be saved, not even to resolve it
  (#221).

- A broken fiber circuit now clears when its last broken assignment is
  unassigned and when it is decommissioned. `is_broken` used to stay true
  until an analysis rewrote one of the circuit's remaining paths, so the
  recovery the guide prescribes for a lost path never produced a "cleared"
  event (#224).

- Pending Changes and Pending Work now show splice plan entries that were
  created, edited, moved or deleted outside the visual editor, and splices
  whose ports changed tray or sit outside any tray. (#270)

- Viewing a splice plan no longer adds an entry to its change log. (#277)

- The draw.io export now shows the splices: lines are drawn between two columns
  of facing fibers, splices between two trays are no longer dropped, and fibers
  landed by their B end are colored. (#271)

- Slack-loop popups and sidebar titles on the netbox-pathways map were blank:
  the layer labelled features by a `name` that `SlackLoop` did not have. Loops
  now expose a read-only `name` matching their display string (#100).

- The `fms_splice_closures` map layer hid closures that had cable entries but
  no splice plan yet. A device now appears once it has a splice plan or a
  closure cable entry (#100).

- The installation instructions (README, docs home page and the Installation
  guide) now include the `python manage.py collectstatic --no-input` step.
  Without it the splice editor and trace view load without their scripts and
  stylesheets on a production install. The Installation guide also gains an
  "Upgrading" section, since the step should be repeated after each plugin
  upgrade: a release may ship new builds of those assets (#246).

- Circuit protection covers the whole route (#241). An active assignment now
  refuses the deletion of the front-to-front cables its path runs through
  (a patch cord between two panels, a splice jumper between two tray ports),
  of the front ports on both ends of such a cable (the far panel port no
  strand lands on) and of the rear ports behind them. The `protecting`
  endpoint, the "Fiber circuits" tab on a cable and the splice editor answer
  for these objects too. Path analysis records the cables in a new
  via-cable index beside the hops; hops, assigned-hop snapshots and route
  keys do not change, and no assignment is broken or rewritten by the
  upgrade. The cord from a path end onto an equipment interface is not on
  the route and stays unprotected. Protection is delete-only: moving a
  protected cable to other ports is still allowed and shows up as a broken
  assignment after the next analysis.

## [0.8.0] - 2026-10-27

### Removed

- **Breaking:** NetBox 4.5 and 4.6 are no longer supported. The plugin now
  requires NetBox 4.7.0 or later (`min_version = "4.7.0"`), and CI tests only
  the latest NetBox 4.7 release. The compatibility shims for the older
  releases are gone:
  - the `DeleteMixin.delete` monkey patch that forwarded the deletion origin
    to NetBox's collector (NetBox 4.7 forwards it natively, so the PortMapping
    guard still lets closure deletions cascade);
  - the `<body>`-first color-mode detection in the splice editor and trace
    view scripts and the matching `<body>` selectors in the FMS stylesheets
    (NetBox 4.7 themes `<html>` only);
  - the `resolve_name(module=None)` fallback used when a port template's
    `resolve_name()` did not accept a `device` argument.
- The plugin devcontainer now builds on the NetBox 4.7 image.

## [0.7.0] - 2026-10-27

### Added

- Fiber faults (#198): `FiberFault` records a fault event on a fiber cable,
  on the whole cable (no strands) or on specific strands, with status
  (open/resolved, `resolved_at` stamped automatically), `reported_at`,
  `location_mark` (validated against the cable's marks), description and
  comments. Adds a Faults menu group, a detail page, an open-faults panel
  with a "Report fault" button on the fiber cable page, the `fiber-faults`
  REST endpoint, GraphQL `fiber_fault` / `fiber_fault_list`, and an
  `is_faulted` filter on fiber strands and fiber cables.
- Fault location (Refs #198, #228): a fault can be located at a closure
  (`located_at`, a device foreign key; deleting the closure deletes its
  faults) or at a distance along the cable (`distance_from_a`, meters from the
  A end), picked by hand (confirmed) or estimated from a jacket mark or an
  OTDR shot (estimated, with a stated note when the estimate cannot be
  computed). With netbox-pathways the distance is placed on the cable's
  current route each time it is shown, and the form can set it from a picked
  route pathway. Adds "Confirm location" and "Re-estimate" actions on the
  fault page and as `confirm-location` and `re-estimate` API actions, a "Fiber
  Faults" group of layers on the netbox-pathways map, and a "crosses a damaged
  cable" ranking and badge in the circuit picker.

### Changed

- Path analysis flags paths crossing an open fault as `is_defective`
  (hops unchanged). Defective paths are refused by circuit assignment, and an
  active assignment on one breaks with reason "Fiber faulted"; resolving the
  fault heals it automatically (fault changes queue re-analysis with reason
  "Fault changed").

## [0.6.0] - 2026-10-19

### Added

- Fiber path analysis (#196): a background analysis derives every fiber path
  from the plant (cable terminations, port mappings, strand landings, splice
  jumpers) into `FiberStrandPath` / `FiberStrandPathHop`, with end
  classification (terminated, or open with a reason), completeness, a
  `route_key` shared by paths following the same cables, and `is_proposed`
  for planned plant. `is_defective` is stored but always false until fault
  data exists (#198). Quarantined shapes (more than two fiber connections,
  loops, dangling strand references) are recorded as `PathAnomaly` rows
  instead of being traced.
- Change queue: plant changes queue their devices (`PathAnalysisQueue`) and
  the `Fiber path analysis` job re-analyzes them one batching window later
  (one run per window); the `Fiber path reconcile` system job rebuilds every
  path from the whole plant daily. Settings `path_analysis_window_seconds`
  (30) and `path_reconcile_interval_minutes` (1440); `reroute_window_ratio`
  (0.2) is reserved for the future re-route search and not read yet. The
  `reconcile_fiber_paths` management command runs a reconcile now. The jobs
  and the command run as a NetBox request, so the assignments they break and
  the `is_broken` flips are change-logged and fire event rules; writes are
  attributed to the job's user or, for the scheduled runs, to an inactive
  service user named by the `analysis_username` setting (`netbox-fms`).
- Assignments: circuits assign analyzed paths. The "Assign fibers" action,
  the rebuilt circuit wizard and `POST
  /api/plugins/fms/fiber-circuits/{id}/assign/` share one picker (groups of
  paths on one route, filtered by ends, pass-through devices and avoid lists,
  ranked by tube contiguity, hop count and strand position), with an
  "Allow incomplete paths" option. Assigning needs change on the circuit
  plus add on fiber circuit paths and honors object-permission constraints;
  acknowledging needs change on the circuit and on the broken assignments.
- Broken circuits: an assignment whose path hops differ from what was
  assigned is marked broken (`FiberCircuitPath.is_broken`, `broken_reason`)
  and the circuit's new `is_broken` field flips with one change-log entry.
  The Acknowledge route action and `POST .../fiber-circuits/{id}/acknowledge-route/`
  accept the new route. A `RouteChangeAuthorization` lets the analysis accept
  a re-route automatically when the end strands are unchanged; today only
  slack-loop insertion writes one, and it clears the circuits riding the cut
  cable only when their assigned path also crosses other cables (a path made
  of the cut cable alone becomes `path_lost` and needs acknowledging).
- Read-only Fiber Paths, Path Anomalies and Analysis Queue pages under
  FMS > Path Analysis, and read-only `fiber-strand-paths`, `path-anomalies`
  and `path-analysis-queue` API endpoints.
- Deletion protection now comes from `pre_delete` guards: a strand, cable,
  provider circuit or front port on an active assignment cannot be deleted.
- `netbox_fms.bulk`: `create_splices(closure, splices, notify=True)` and
  `assign_tubes(closure, assignments, notify=True)` write many splices or
  tube assignments with a few bulk statements and store exactly what the
  per-object saves store. `notify=True` (the default) sends `post_save`
  for each object afterwards, so change logging and every receiver keep
  working; `notify=False` is for imports: no per-object signal, and the
  writer keeps the search cache and the closure's splice-plan staleness
  up to date itself.
- `create_closure_cable` and `link_cable_topology` accept `notify`; with
  `notify=False` the ports of a cable end are provisioned without
  per-object signals and the device's port counters and the search cache
  are brought up to date in bulk.
- `networkx` is a new runtime dependency.
- GraphQL list fields take a `filters` argument (#210), with NetBox's lookups
  (`exact`, `i_contains`, `in_list`, ...; numbers via `filter_lookup`,
  `range_lookup` or `comparison_lookup`), enum values for choice fields, and
  nested filters or `*_id` for related objects, plus the standard NetBox
  `id`, tag, custom-field and change-log filters. Buffer tube, ribbon, fiber
  strand and cable element lists are filterable too.

### Changed

- The trace view reads the stored path instead of re-walking the plant per
  hop. An unspliced `splice` port is no longer a complete path end.
- Calculated loss, provider-circuit tracking, strands-in-use and the cable
  "Fiber Circuits" tab now derive from the hops of active assignments.
- The `protecting` endpoint keeps all six reference types; `rear_port` and
  `splice_entry` now resolve through the assigned front ports.
- A cable's ports, port mappings and strand links are provisioned with
  four bulk statements per cable end instead of a save per object.
- Applying a splice plan and auto-assigning tubes write through the bulk
  writers. A new splice no longer logs the empty cable "update" that
  followed its "create". Applying a plan now marks the closure's other
  plans stale, and a plan whose additions name a port twice is refused
  with a validation error that rolls the whole apply back instead of
  failing on a database constraint. Auto-assign is all-or-nothing.
- Every model view is registered with `register_model_view` and mounted by
  `get_model_urls` (#213), so route names always match the names NetBox's
  buttons reverse. URL paths and names are unchanged; the detail routes that
  were declared twice are gone, and cable elements gain their changelog and
  journal pages.

### Removed

- **Breaking.** `FiberCircuitNode` and the `fiber-circuit-nodes` endpoint.
  `FiberCircuitPath` loses `origin`, `destination`, `path` and `is_complete`
  and gains `strand_path`, `active`, `assigned_hops`, `delivered_incomplete`,
  `is_broken` and `broken_reason`. Assignments are created only through
  `assign`: no POST on `fiber-circuit-paths`, no add form. The `retrace`
  action, `FiberCircuitPath.from_origin`, `rebuild_nodes`,
  `trace_fiber_path` and `create_circuit_from_proposal` are gone.
- **Upgrade note.** Migration 0039 deletes every existing fiber circuit path
  and clears the provider-circuit projection; circuits keep their metadata.
  After upgrading, run `python manage.py reconcile_fiber_paths` (or wait for
  the reconcile job, which runs when the worker starts) and re-assign each
  circuit's paths through "Assign fibers" or the `assign` API action. Until
  a circuit is re-assigned its cables are not deletion-protected.
- The route planner `netbox_fms.provisioning.find_fiber_paths` and
  `FiberCircuit.find_paths`: nothing called them once paths were derived by
  the analysis and assigned from the picker, which carries the contiguity
  rule as `assignment.is_contiguous`.

### Fixed

- List-page buttons no longer link to `.../None` (#191). Every Import button
  pointed at a route name NetBox does not resolve; the import routes are now
  named `<model>_bulk_import`. Lists whose model has no import or bulk-edit
  view stop offering those buttons, and the Fiber Circuit Paths list offers
  only Export: assignments are made from a circuit's "Assign fibers" action.
- Migration `0039_fiber_path_analysis` no longer fails with "cannot ALTER
  TABLE ... because it has pending trigger events" on databases that hold
  fiber circuit paths.
- The GraphQL schema is now registered with NetBox (#202). It never was, so
  no netbox-fms model was queryable at `/graphql/`; every model now is, with
  color fields typed as strings.
- Applying a splice plan now completes NetBox's own interface paths through
  the new splices. NetBox retraces cable paths only when a cable is saved,
  and splice-plan apply wrote its splice jumpers without that save, so an
  interface's Connection panel, `/trace/` and the API's connected endpoints
  kept ending at the closure. Paths through the spliced ports are now
  rebuilt as part of the apply. To repair splice plans applied before this
  fix, run `python manage.py repair_cable_paths` (add `--dry-run` to only
  count the stale paths).
- Port labels re-rendered in bulk (after a cable rename or a tube
  assignment, with a template that uses the affected token) are indexed
  for search again; the search cache kept the previous labels.
- The circuit wizard no longer proposes strands that enter a multi-tube
  cable on one buffer tube and leave on another. Rear ports are now paired
  across a cable by connector number, the same way the fiber trace crosses
  it, so a fiber that does not exist can no longer be offered. Strand
  adjacency also stops at a tube or ribbon boundary (the last fiber of
  tube 1 and the first fiber of tube 2 are not contiguous), and the
  default ranking now puts adjacency ahead of hop count so the strands of
  one circuit stay on the same tube and route. Callers passing an explicit
  priority list are unaffected. (#197)
- Fiber circuit paths now trace across a cable linked onto pre-existing
  rear ports when either end lands on more than one rear port (for
  example two ODFs joined by a two-tube cable). Linking set the cable
  profile but left every termination's connector empty, so the trace
  could not tell which far rear port continued the fiber and stopped at
  the cable, reporting the path incomplete. Linking now numbers each
  end's connectors in strand order, and a data migration repairs cables
  already linked this way. (#191)

## [0.5.1] - 2026-10-05

### Fixed

- The splice editor and fiber trace view render in dark mode again on
  NetBox 4.6 and later. NetBox 4.6 stopped mirroring the color mode onto
  `<body>`, so the editor's dark column backgrounds, glows, and boosted label
  colors never applied. Theme detection now reads `<html>` and still honors
  NetBox 4.5's `<body>` toggle, so FMS panels no longer keep the light
  palette after switching to dark mode on NetBox 4.5.

## [0.5.0] - 2026-09-25

### Added

- Port name templates. Two optional `PLUGINS_CONFIG` settings,
  `front_port_name_template` and `rear_port_name_template`, render the
  write-once names of FMS-provisioned ports from the label token set
  (minus the tray tokens). Every name of a cable end is rendered and
  pre-checked before anything is written -- column length, uniqueness
  among the new ports, and freedom from existing port names on the
  device -- and any failure, a broken template included, names that
  whole cable end by the pk-based grammar instead and reports why: as a
  warning message in Link Topology and the closure cable wizard, on
  stderr in `convert_port_names`, and in the NetBox log at startup for
  templates that cannot compile. `convert_port_names` now converges
  existing cables on the configured templates. (#180)
- Splice tray utilization. Every tray now reports tubes assigned, strands
  landed, and live splices against its TrayProfile capacity on the closure
  Fiber Overview tray card, in the assign-tube modal (with free strands per
  tray), on Tube Assignment lists and detail pages, and as the tray
  `capacity` the visual splice editor receives. Trays past any limit are
  flagged "Over capacity" but assignments are never refused; only
  auto-assign declines to overfill a tray on its own. (#89)
- `TrayProfile.tube_capacity`, an optional limit on the number of buffer
  tubes a tray holds. Blank means no limit. (#89)
- Module Type detail pages (Devices > Module Types) now show the FMS
  tray profile details -- role, capacities, description, and a link to
  the profile -- when the module type has one, or an "Add Tray Profile"
  action when it does not.
- The trace engine crosses provider circuits: a trunk cable landing on a
  `CircuitTermination` hops the core Circuit to its other termination and
  keeps walking, recording the span as an opaque `provider_circuit` path
  entry. Back-to-back circuits chain; dangling terminations end the trace
  incomplete. (#135)
- Fiber circuits carry an automatically synced `provider_circuits`
  relation derived from their traced paths, shown on the detail page,
  in the trace view, and in the API. Provider circuits carrying an
  active fiber circuit are protected from deletion, like cables and
  ports. (#135)
- New fiber-circuit filters `provider_id` and `provider_circuit_id`, and
  a `provider_circuit` reference type on the protecting endpoint, answer
  "which fiber circuits ride provider X / core circuit Y". (#135)
- Both sample datasets lease one backbone segment from a provider
  (`DF-EAST-01` between CL-03 and Hub-East in `--simple`, one NO->SO Path
  A segment in the full set) so a sample fiber circuit crosses a provider
  circuit and demonstrates the derived `provider_circuits` relation. (#135)

### Changed

- `TrayProfile.max_fibers` is renamed `splice_capacity` and defined as the
  number of splice positions, each joining one A-side and one B-side
  strand. Stored values are unchanged, matching what the documentation
  already asked for. Auto-assign now reserves strands against twice the
  splice capacity, so a 24-position tray takes two pairs of 12-fiber tubes
  instead of one. The field is exposed on the REST API, GraphQL (as
  `spliceCapacity`), import, bulk edit, and list views. (#89)
- Link Topology no longer renames adopted ports: ports that already exist
  on a panel or module keep the names they were designed with, since
  nothing in FMS depends on a port's name. (#180)
- `convert_port_names` only renames ports FMS created, judged by placement:
  front ports on a splice tray, or at device level with a name the
  DeviceType's templates do not account for. Ports on any other module
  are left alone, and a rear port is left alone as soon as one of its
  mapped front ports is. (#180)

### Fixed

- Toolbar pills (the splice editor view and filter pills) now take their
  hover tint from the shared `--fms-hover` theme token instead of a
  hardcoded white overlay, so they show a visible hover state in the
  light theme too, where the white overlay was invisible. (#179)
- Link Topology now shows the warnings the linking service returns (a
  missing cable profile, a port name template fallback) as messages after
  the redirect; they were computed and dropped.
- `create_sample_data` now refreshes planner statistics between build
  phases. The whole build runs in one transaction, so the planner never
  saw the rows it was creating and, once the tables held 100k+ rows,
  chose seq-scan nested loops for every later query; the full dataset
  took hours instead of minutes.

## [0.4.1] - 2026-09-22

### Changed

- Tube rows on the Fiber Overview tab (assigned tubes in each tray and
  the Unassigned Tubes list) now highlight on hover, making it easier to
  track which tube is being assigned on closures with many tubes. (#176)
- PortMapping protection now follows the individual port pair instead of
  the whole device. A mapping is blocked from out-of-band edits only when
  a FiberStrand has landed on its front port, when any mapping on its
  rear port serves such a strand, or when a non-archived splice plan
  splices its front port. Unrelated port pairs on a device that also
  hosts FMS cables -- and the far end of a trunk brought into FMS on one
  side only -- stay editable through the normal NetBox UI and API. (#172)

- `import_live_state` (and the import-from-device action built on it) is
  now an idempotent sync: live pairs the plan's own entries already cover
  are skipped (`skipped_existing`) instead of failing the import on the
  plan's unique constraints, and pairs whose fibers are claimed by another
  active plan on the same closure are skipped (`skipped_claimed`) instead
  of failing the whole import with a validation error. Import from Device
  on a seeded plan therefore only picks up live splices the plan does not
  know about yet.

### Fixed

- New splice plans created through the web form or the REST API (including
  the visual editor's quick-create modal) now bootstrap their entries from
  the closure's live splice state, so a fresh plan on a live closure reads
  as "keep everything" instead of marking every existing splice as a
  pending delete. Live pairs on unassigned tubes still cannot become
  entries and keep appearing in the Unassigned tubes warning bucket. (#174)

## [0.4.0] - 2026-09-21

### Added

- Bulk maintenance-impact queries on
  `/api/plugins/fms/fiber-circuits/protecting/`: GET now accepts
  repeated query parameters (`?cable=1&cable=2`) in addition to
  comma-separated IDs, and a new POST form takes reference ID lists in
  the body for large sets, returning the deduplicated affected circuits
  in `results` plus a `by_reference` map of every input ID to the
  circuit IDs it affects. POST requires only the view permission and
  works with read-only API tokens; malformed reference types or IDs now
  return HTTP 400 instead of crashing. (#134)

- Port label templates: every FrontPort and RearPort provisioned by FMS
  now carries a human-readable label rendered from a sandboxed Jinja2
  template -- by default the cable's display label, tube name and color,
  ribbon name, strand color, and the absolute cable-wide fiber number.
  Templates are configurable plugin-wide via the
  `front_port_label_template` and `rear_port_label_template` keys of
  `PLUGINS_CONFIG['netbox_fms']` (an empty string opts a target out of
  label management). Saving the linked cable re-renders the labels of its
  provisioned ports, and a new `rerender_port_labels` management command
  backfills labels on existing data. (#69)

- Port label templates can reference the splice tray: new front-port
  tokens `{{ tray }}` (the assigned tray module) and
  `{{ tray_position }}` (the tube's position on it), resolved from the
  tube's TubeAssignment on each closure. Assigning or unassigning a
  tube re-renders the cable's labels when a configured template uses a
  tray token; tray-free templates (the defaults included) skip the
  re-render entirely. (#69)

### Changed

- Generated port names for NEWLY provisioned cables are now fixed,
  machine-facing, write-once identifiers built from the dcim.Cable
  primary key and the strand's absolute cable-wide fiber number
  (ArcFM/OSP convention): front ports are `{cable.id}:F{position}`
  (e.g. `1043:F25`), rear ports `{cable.id}:T{n}` for a buffer tube,
  `{cable.id}:R{n}` for a ribbon, and the bare `{cable.id}` for a
  tight-buffer cable. The pk is immutable, so the rename-on-cable-save
  sync is gone: relabeling a cable re-renders port labels (the display
  layer) but never renames ports. Existing data is untouched unless the
  new opt-in `convert_port_names` management command is run; it renames
  legacy ports within their existing rear-port structure, skipping any
  cable whose new names would collide. (#153)
- Rear ports now mirror the cable's physical hierarchy on newly
  provisioned cables: ribbon-in-tube and central-core ribbon
  constructions get one rear port PER RIBBON (the mass-fusion splice
  unit) instead of collapsing ribbons into their tube's rear port or a
  single cable-wide port. Derived cable profiles and termination
  connectors follow the ribbon grouping, and the default rear-port
  label template now renders the ribbon name. Already-provisioned
  ribbon cables keep their old rear-port structure. (#153)
- Fiber circuit path form: origin and destination are now API-backed
  dropdowns scoped by new Origin Device / Destination Device selector
  fields, matching the NetBox cable connection form. Each port option
  shows its parent device, and editing a path preselects the devices
  from the saved ports. Previously every front port in the database was
  rendered into the page, which made the form unusable when port names
  repeat across devices and extremely slow on large databases. (#137)
- Splice plan entry form: plan, tray, and both fiber dropdowns now chain
  off a new Closure selector field (back-filled from the plan when
  editing), and Fiber A is additionally narrowed to the selected tray's
  ports, mirroring the model's own validation rules. Fiber options show
  their parent device.
- Fiber cable form: a new optional Device selector narrows the cable
  dropdown to cables terminated at that device.
- Closure pickers on the splice plan, closure cable entry, and tube
  assignment forms now offer the advanced device selector modal.
- CI now tests against the latest NetBox 4.5 and 4.6 releases (4.5.10
  and 4.6.10, previously 4.5.4 and 4.5.5); the README compatibility
  matrix reflects NetBox 4.5-4.6 support.
- CI now also tests against NetBox 4.7.0; the README compatibility
  matrix reflects NetBox 4.5-4.7 support. The cable-profile monkey
  patches in `monkey_patches.py` (CableProfileChoices.CHOICES/
  ._choices, the Cable `profile` field's choices, and
  Cable.profile_class) were verified against a running NetBox 4.7.0 /
  Django 6.1 environment; no source changes were needed.

### Fixed

- Tracing a fiber circuit through a multi-tube trunk cable (one rear port
  per tube, distinguished by `CableTermination.connector`) no longer
  crosses onto a different tube at the far end: the trace now matches the
  near termination's connector to the far termination's connector instead
  of picking an arbitrary rear port. Cables where neither end records a
  connector (both single-RP) still trace unchanged, and a single-RP cable
  where only the near end records a connector (the far end doesn't) still
  traces, since a lone rear port on each side leaves nothing to
  disambiguate. A multi-tube near end crossing to a connector-less far end
  now reports incomplete instead of guessing which far tube it lines up
  with, and the same applies when both ends are connector-less but the far
  end has more than one rear port. A trace that reaches a far rear port
  with no `PortMapping` at the entered position now stops and reports
  incomplete instead of grabbing an unrelated front port and continuing on
  the wrong fiber. (#168)

- `create_sample_data` now retraces every stale core `CablePath` after the
  splice jumpers between closures exist: the jumper cables are
  bulk-created with hand-built `CableTermination` rows to keep the
  command fast, which bypasses `Cable.save()` and NetBox's own path
  recalculation, so any patch cable created before its splices existed
  was left with a dead core trace that stopped at the first closure. The
  core trace now matches the plugin's own FMS trace for both the full
  build and `--simple` mode. (#96)

- The diff/apply engine now sees splices on device-level front ports
  (unassigned buffer tubes) instead of silently ignoring them: a planned
  splice on an unassigned tube was rendered by the visual editor but
  never created on apply, and a live jumper whose tube got unassigned
  could never produce a "remove". `get_live_state()` and
  `get_desired_state()` consider every closure front port; pairs not
  attributable to a tray are grouped under the `UNASSIGNED_TRAY_ID = 0`
  bucket, which Pending Work, the apply confirmation, the diff API
  (key `0`) and the draw.io export surface as a distinct "Unassigned
  tubes" warning group. Importing live state skips pairs with no
  tray-mounted port and reports the skipped count instead of dropping
  them silently. (#164)

- `sync_tube_assignment_ports()` now refuses to park strand front ports
  on a module that is not a splice tray, logging a warning instead --
  defence in depth behind `TubeAssignment.clean()` for write paths that
  bypass model validation (raw ORM writes, scripts). (#157)
- A FiberCable created without strand links (e.g. through the plain
  FiberCable form on an already-wired cable) was a dead end: the Fiber
  Overview showed 0/N linked strands with no action, and the
  link-topology service refused to touch a cable that already carried a
  FiberCable. The overview now offers "Link Strands" on such rows, the
  modal skips the type selector (the existing FiberCable fixes it), and
  `link_cable_topology` links strands into the existing FiberCable --
  adopting the device's ports or provisioning them -- and fills in the
  missing cable profile. (#87)

- A `TrayProfile` can no longer leave the splice-tray role (or be
  recreated as an express basket) while `TubeAssignment` rows still
  reference trays of its module type: the flip previously saved
  cleanly and stranded the assignments -- and their tray-parked strand
  front ports -- on a module the rest of the plugin treats as
  splice-incapable. The validation error names the affected closures
  so the operator can re-point or delete the assignments first. (#105)

- The Cable detail page no longer offers "Link Fiber Cable" on splice
  jumpers (cables joining front ports of a single closure, as created
  by applying a splice plan), and `FiberCable` now refuses to attach to
  such a cable everywhere (form, CSV import, REST API). Linking a
  jumper made it reappear in the closure's Fiber Overview as if it were
  real fiber topology. (#132)
- Gland label updates now refuse a closure/cable pair with no physical
  relationship: `ClosureCableEntry` validates that the fiber cable's
  dcim.Cable terminates on the closure, and the gland-label endpoint
  returns 404 for a mismatched pair instead of recording a bogus
  entrance label. (#133)
- Deleting a splice closure with live (applied) splices no longer fails
  with "PortMappings on FMS-managed devices can only be modified
  through the FMS plugin": the PortMapping guard now lets a deletion
  cascade through when it originates from the device itself, while
  direct PortMapping deletion and port deletion stay blocked. On NetBox
  4.5 a monkey patch makes DeleteMixin forward the deletion origin to
  its collector, which upstream only does since 4.6. (#136)
- The visual splice editor no longer loses saved connections after a
  reload. The closure-strands endpoint only recognized plan entries and
  live splices whose front ports sit on tray modules, but a strand's
  closure-side port legitimately lives at device level while its buffer
  tube is unassigned -- such splices saved fine and then never
  rendered (ghost lines from other plans, which are fetched without
  that filter, still showed). The endpoint now keys its plan/live
  lookups on all of the closure's front ports and prefers the
  closure-local port over the far end when a strand's tube is
  unassigned. (#108)

## [0.3.0] - 2026-08-25

### Added

- Splice editor express support: the splice detail panel shows an Express
  row with a Set/Clear toggle for planned splices, and a toolbar "Express"
  mode marks new connections as pass-through at creation time. The
  bulk-update endpoint now accepts and persists `is_express` on added
  entries (it previously dropped the flag), the closure-strands API exposes
  `plan_is_express` per strand, and express plan splices render with a
  distinct tight-dash line style. (#117)
- Splice editor: new "Tube" mode bulk-splices two buffer tubes
  fiber-to-fiber. Click a tube header on each side; when both tubes have
  the same number of unspliced fibers, the editor queues 1:1 pending
  splices in positional order (already spliced, pending, or
  circuit-protected fibers are skipped). Mismatched or fully spliced
  tubes get an explanatory status message instead. (#116)
- Splice editor: errors and blocked-action warnings now appear as
  persistent, dismissible alerts above the canvas instead of the 3-second
  stats bar flash (informational status keeps the flash). The editor also
  shows preflight warnings on load when buffer tubes are not assigned to
  any splice tray, when no splice plan exists for the closure, or when
  only non-draft plans exist. Fixes #115.
- DIN IEC 60304 fiber color scheme -- `FiberCableType.color_scheme` now
  offers the German DIN VDE 0888 fiber sequence (Red, Green, Blue, Yellow,
  White, Grey, Brown, Violet, Turquoise, Black, Orange, Pink) alongside
  EIA/TIA-598 and ABNT NBR 14771. The default is unchanged. Refs #107.
- Device pickers in the wizard flows (closure cable wizard far end device,
  circuit wizard origin/destination devices, slack loop insertion closure)
  now offer NetBox's object selector popup, allowing devices to be found
  by site, location, rack, and other filters instead of scrolling a flat
  list of all devices. Fixes #88.
- Splice closure creation wizard: **FMS > Add Splice Closure** creates the
  closure Device with named "Tray 1..N" module bays, tray modules, and
  optional express basket bays in one atomic action. Requires tray
  ModuleTypes marked with a TrayProfile.
- Closure cable wizard: **Add Cable** on a closure's Fiber Overview tab
  creates the dcim.Cable, FiberCable, per-tube rear ports, per-strand
  front ports, port mappings, cable terminations, cable profile, and blank
  gland entries at both end devices in one atomic three-step flow. This is
  the first UI path that can create a cable between two bare closures.
- `FiberCableType.color_scheme` -- selects the fiber strand color standard
  (EIA/TIA-598, the previous hardcoded behavior and still the default, or
  ABNT NBR 14771 for Brazilian plant) used to auto-assign strand colors at
  FiberCable creation. Changing the scheme later does not recolor existing
  cables, mirroring component-template semantics. Exposed in forms, CSV
  import, bulk edit, filters, table column, REST API, and GraphQL.
  Buffer tube and ribbon template color pickers now group choices by the
  parent type's standard (position-ordered, with an "Other" fallback
  group). Fixes #60.
- Tube assignments now manage dcim port placement: assigning a buffer tube
  to a splice tray moves the tube's closure-side strand FrontPorts onto the
  tray module, re-pointing follows tray/tube changes, and deleting the
  assignment returns the ports to device level. Ports already owned by a
  different module block the save with a list of conflicts until the new
  `confirm_reassign` flag (form checkbox / REST field) is set. This is what
  makes applied splices visible to the splice-state reader, which only
  considers FrontPorts on tray modules. Pre-existing assignments are not
  back-filled; re-save an assignment to sync its ports. (#68)
- `terminated_device_id` filter on FiberCable (REST API and UI): cables with
  a dcim termination on the given device. The Closure Cable Entry form's
  Fiber Cable dropdown now chains on the selected Closure so only cables
  physically terminated at that closure are offered. (#92)
- `closure_id` filter on BufferTube (REST API and UI): tubes of fiber
  cables entering a given closure, via ClosureCableEntry. The Tube
  Assignment form's Buffer Tube dropdown now chains on the selected
  Closure so only tubes of cables entering that closure are offered. (#58)

### Changed

- The splice editor's "Save & Apply" action is now "Save & Submit for
  approval": it saves the pending entries and transitions the draft plan
  to `pending_approval` instead of applying splices directly. Applying
  happens later from the approved plan's detail page or the closure's
  Pending Work tab. After a successful submit the editor switches to
  read-only mode, since only draft plans are editable. (#112)
- The splice plan REST endpoint now accepts `status` writes and enforces
  the plan lifecycle on them: draft plans can be submitted for approval
  by any user with change permission (`submitted_by` is filled in from
  the requesting user), while approving, rejecting another user's
  submission, reopening, or archiving a non-draft plan requires the
  `approve_spliceplan` permission. New plans must still be created as
  drafts. Previously `status` was silently ignored on write. (#112)

- The "Fiber Cable" card on NetBox's Cable detail page now links to the FMS
  FiberCable instance, so Cable -> FiberCable navigation is one click away
  (the reverse link already existed). (#57)
- Import forms now declare choice fields as `CSVChoiceField` (`construction`
  and `color_scheme` on FiberCableType, `storage_method` on SlackLoop) so the
  bulk-import UI documents the valid values for each column.
- Docs: documented the full splice-closure preparation workflow (closure device, tray module types with TrayProfiles, module bays/modules, ClosureCableEntry before TubeAssignment, tray-module FrontPorts) in the quickstart and splice-planning guide; added TrayProfile and TubeAssignment to the splice-planning core objects and a Tray Assignments section to the device fiber overview guide. Removed patch-panel framing -- the plugin's workflows are closure-centric and patch panels are not modeled at this time. Fixed the quickstart incorrectly stating that a SpliceProject is associated with a closure (the SplicePlan targets the closure; the project is an optional grouping).

### Removed

- The Provision Ports flow: the modal on the FiberCable page, the
  `provision_strands()` helper, and the `/api/plugins/fms/provision-ports/`
  REST endpoint (breaking). It created ports without cable terminations,
  leaving them invisible to the Fiber Overview and untraceable. Greenfield
  port creation is handled by the closure cable wizard; adopting existing
  ports remains covered by Link Topology.

### Fixed

- The splice plan apply endpoint
  (`POST /api/plugins/fms/splice-plans/{id}/apply/`) no longer bypasses the
  approval workflow. Applying now requires the plan to be in `approved`
  status (other statuses get a 409 with an explanatory message) and the
  requesting user to hold the `approve_spliceplan` permission (403
  otherwise). The status gate is enforced in the `apply_diff()` service so
  every apply path is covered, and the closure Pending Work batch apply now
  requires `approve_spliceplan` as well. After a successful apply the plan
  automatically transitions to `archived`, matching the batch apply
  behavior. (#111)
- Fiber Overview no longer lists the front-port jumper cables that applying a
  splice plan creates. The cable table now shows only cables that terminate on
  a rear port of the closure or that already carry a FiberCable, so splice
  jumpers no longer appear as unlinked cables offering a "Link Topology"
  button, and the Cables counter no longer counts them. The link-topology
  endpoint also rejects cables outside the closure's fiber topology. Fixes #93.
- The splice editor's "Save & Apply" button saved the entries and then
  form-POSTed to the read-only pending-changes page, which only accepts
  GET -- the browser landed on a 405 error page after a half-finished
  operation. The renamed "Save & Submit for approval" flow now performs
  every call with fetch and reports success or failure in the editor's
  alert area instead of navigating away. When the closure had no plan
  yet, the same button skipped the plan quick-create step and died with
  "No bulk update URL"; it now opens the quick-create modal first, just
  like plain Save. (#112)
- The Splice Editor tab on a closure device no longer loads an arbitrary
  splice plan. Plans are now selected deterministically: draft plans first
  (oldest by creation order), then pending approval, approved, and archived
  as a fallback. An explicit `?plan=<id>` query parameter opens a specific
  plan and returns 404 when the id does not belong to the closure. When the
  closure has more than one draft plan the tab renders a plan selector, and
  when only non-draft plans exist the editor loads read only with a warning
  naming the plan status and a link to create a new draft. Fixes #113.
- Splice editor: the "Create Splice Plan" quick-add modal now renders its
  inputs and creates the plan. The fragment iterated form fieldsets as if they
  were bound fields, so the modal opened empty. It now renders a minimal,
  static form -- the closure as a hidden field pre-filled from the editor
  context, plus name and description -- with no dynamic-select widgets, which
  cannot initialize in injected markup. The splice-plan quick-add API endpoint
  also accepts the modal's form-encoded payload, which it previously rejected
  with "closure: This field is required". (#114)
- The Slack Loops layer on the netbox-pathways interactive map now declares a
  `url_template`, so the map sidebar's detail pane shows a "View Details" link
  to the slack loop instance. Refs jsenecal/netbox-pathways#81.
- Bulk edit forms no longer silently overwrite choice fields that were left
  untouched: `construction`, `sheath_material`, `deployment`, `fire_rating`,
  and `mark_unit` on FiberCableType, `element_type` on CableElementTemplate,
  `storage_method` on SlackLoop, `status` on FiberCircuit, and `tray_role` on
  TrayProfile now offer a blank "no change" option, matching the existing
  `marker_type` fields. Previously the first choice was preselected and
  applied to every selected object on save.
- `create_sample_data` no longer passes the removed
  `SlackLoop.length_unit` kwarg (which crashed both full and --simple
  modes) and sets `mark_unit` on the sample cable types so slack loop
  marks remain expressed in meters. (#56)
- Navigation: the Fiber Circuit Paths and Splice Plan Entries menu
  entries now show the create (+) button for users with the matching
  add permission. (#63)
- "Apply all Approved Plans" on the closure Pending Work tab raised
  `TransactionManagementError` ("select_for_update cannot be used outside
  of a transaction") because the plan queryset was locked before entering
  the atomic block. The whole apply-all operation now runs inside a single
  transaction. ([#65](https://github.com/jsenecal/netbox-fms/issues/65))
- `create_sample_data` provisioned FrontPorts and Interfaces with
  `bulk_create()`, which skips `post_save` and leaves NetBox's device
  counter caches (`front_port_count`, `interface_count`) at zero. Since
  device component tabs hide when their counter badge is empty, the Front
  Ports tab disappeared from provisioned devices even though the ports
  existed. The command now emits `post_save` for each bulk-created
  component, mirroring NetBox core's own pattern. (#62)
- Link Topology: cables terminated on multiple rear ports now map all
  strands. Per-rear-port positions are offset into global strand
  positions instead of clobbering each other, which previously linked
  only the first module's front ports and reported a spurious count
  mismatch. (#64)

### Security

- Four custom API views bypassed NetBox object-level permissions. The
  fiber-circuit-nodes viewset and the fiber-circuits/protecting view
  ignored `ObjectPermission` constraints, serving every row to any user
  with a model-level view permission; the fiber-claims and
  closure-strands views required only authentication, disclosing splice
  plans, strand maps, and circuit names to users with no permissions at
  all. All querysets feeding those responses are now restricted to the
  requesting user's permitted objects, matching the enforcement the
  `NetBoxModelViewSet`-based endpoints have always had. Reported
  alongside jsenecal/netbox-pathways#123.

## [0.2.0] - 2026-05-26

### Added

- `FiberAttenuationSpec` model -- per-wavelength manufacturer max attenuation (dB/km) attached to a `FiberCableType`. Multiple rows per cable type let one product cover several operating wavelengths (1310/1550/1625, 850/1300, CWDM/DWDM grid). Unique on `(fiber_cable_type, wavelength_nm)`. Full plugin checklist (forms, tables, filters, views, urls, REST + GraphQL, navigation, templates).
- `FiberCableType.get_attenuation(wavelength_nm)` helper returning the max-loss spec value (Decimal dB/km) or `None`.
- `FiberCable.calculated_loss_db` -- per-cable read-only `@property` returning `[(wavelength_nm, loss_db), ...]` tuples computed as `glass_length_km * spec.max_loss_db_per_km` for each spec on the cable type. Empty when `glass_length` is unresolvable or no specs exist.
- `FiberCircuitPath.calculated_loss_db` is now a read-only `@property` returning `[(wavelength_nm, loss_db), ...]` tuples; it consumes per-cable values from `FiberCable.calculated_loss_db` and intersects wavelengths across all cables in the path.
- `FiberCircuitPath.get_calculated_loss_db(wavelength_nm=None)` helper returning the Decimal loss at a single wavelength (defaults to the path's own `wavelength_nm`).
- `FiberCable.clean()` now rejects a linked `dcim.Cable` whose `type` is not a fibre type (one of `FIBER_CABLE_TYPES`: SMF/MMF variants).
- `FiberCableType.outer_diameter` (FloatField, mm-implicit) -- manufacturer spec for the cable's outer diameter; required input for conduit-fill and pull-tension calculations.
- `FiberCableType.twist_factor_ratio` (FloatField, dimensionless) -- manufacturer spec for the helical pitch / lay factor; the ratio of glass-length excess over sheath length.
- `FiberCableType.mark_unit` (CharField, `CableLengthUnitChoices`, blank) -- the unit of the distance markings printed on the cable jacket by the manufacturer. Empty means "no sheath markings on this cable type".
- `FiberCable.glass_length` -- read-only property computing `cable.length * (1 + fiber_cable_type.twist_factor_ratio)` in the cable's `length_unit`. Returns `None` when either operand is missing. Exposed in REST and GraphQL.
- `FiberCable.start_mark` / `end_mark` (Decimal max_digits=10 dp=2, nullable) -- absolute sheath-distance reference frame at the A-end and B-end of the cable, read in the cable type's `mark_unit`. `save()` swaps the two if inverted; `clean()` checks non-negative and that the type declares a `mark_unit`.
- `FiberCable.installed_by` -- FK to `tenancy.Tenant`, `on_delete=PROTECT`, nullable. Names the contractor or workforce that physically installed the cable.
- `SlackLoop.mark_unit` -- read-only `@property` delegating to `fiber_cable.fiber_cable_type.mark_unit`. The model `__str__` and detail templates now use this.
- Forms (main / import / bulk-edit), table, REST + GraphQL serializers/types, search index display, and detail templates updated for the cable-type fields and the derived FiberCable property.
- Canonical normalize-toolkit CI/CD shape: 5 GHA workflows (`ci.yml`, `publish.yml`, `docs.yml`, `release-drafter.yml`, `pr-title.yml`) + `.github/release-drafter.yml`.
- `.pre-commit-config.yaml` with ruff hooks + standard pre-commit-hooks + a `commit-msg` stage that rejects AI/Claude attribution lines.
- `.git-template/hooks/commit-msg` (canonical hook tracked in-tree, referenced by pre-commit).
- `uv.lock` committed for reproducible CI/dev environments.

### Changed

- Forms (main / import / bulk-edit / filter), tables, REST + GraphQL serializers/types, search index display_attrs, and detail templates updated for the three additions and the SlackLoop unit move.
- CI: switched dependency installation to `uv` for faster caching; expanded matrix testing now uses self-contained `configuration.py` (no reliance on NetBox's example) with `DATABASES` in PostGIS form. Codecov upload uses OIDC (tokenless).
- `publish.yml` split into `build` (unprivileged) + `publish-to-pypi` (`environment: pypi` with `id-token: write`).
- `pyproject.toml`: added `extend-exclude = ["**/migrations/*.py"]`, ignored `N806` globally (Django `User = get_user_model()` idiom), explicit `[tool.ruff.format]` config, bumpver `CHANGELOG.md` file pattern so the Unreleased section is promoted on every version bump.
- README aligned to canonical skeleton (badges, Compatibility table, Documentation links, Contributing section).

### Removed

- `FiberCableType.fiber_type` and the plugin's `FiberTypeChoices` -- this duplicated NetBox's built-in `dcim.Cable.type` (`CableTypeChoices`). The fibre classification (SMF/MMF, OS1/OS2/OM1..5) now lives only on the `dcim.Cable` instance; `FiberCable.clean()` validates the linked Cable carries a fibre `type` from `FIBER_CABLE_TYPES`. Detail templates that previously rendered `get_fiber_type_display` now read `cable.get_type_display`.
- `FiberCircuitPath.calculated_loss_db` as a stored field -- replaced with a computed property (see Added). Forms no longer accept a manually entered value.
- `SlackLoop.length_unit` -- redundant with `FiberCableType.mark_unit`. The marking unit is a manufacturer/type property, not a per-instance choice; the existing `length_unit` field is dropped and any pre-existing values are backfilled into the cable type's `mark_unit` (modal value per type) by the migration before the column is removed.

### Fixed

- PyPI wheel now ships the plugin's `static/` directory -- the built-in stylesheets (`css/splice_editor.css`, `css/fms-components.css`) and bundled JS (`dist/splice-editor.min.js`, `dist/fms-htmx.min.js`, `dist/trace-view.min.js`, plus sourcemaps). Previously `pyproject.toml` `package-data` only listed `templates/**/*`, so `pip install netbox-fms` produced an install with no static assets and `collectstatic` had nothing to copy, causing 404s on the splice editor page (#48). The TypeScript source, `node_modules/`, and esbuild config are intentionally excluded -- they are only needed to rebuild the assets, not to run them.

## [0.1.0] - 2026-02-18

First public release of NetBox FMS, a fiber management plugin for NetBox 4.5+.

### Added

- **FiberCableType / FiberCable** -- blueprint and instance pattern for fiber cables with auto-instantiation of buffer tubes, ribbons, strands, and cable elements.
- **Four construction cases** -- loose tube, ribbon-in-tube, central-core ribbon, and tight buffer.
- **Splice planning** -- `SpliceProject` and `SplicePlan` with strand-to-strand entry mapping, diff computation against live state, quick-add workflow, and draw.io export.
- **Fiber circuits** -- end-to-end circuit provisioning with DAG-based pathfinding, multi-hop tracing, and protection circuit queries.
- **Device fiber overview** -- aggregated fiber view per device with closure cable entry management and gland labeling.
- **Slack loops** -- tracking of slack loop locations and storage methods at splice closures, with insert-into-closure workflow.
- **Link topology** -- cable topology linking with port provisioning and cable profile assignment.
- **Full API coverage** -- REST API (21 serializers, 20 viewsets) and GraphQL (16 types) for all models.
- **Search integration** -- `FiberCableType`, `FiberCable`, `SplicePlan`, `SpliceProject`, `FiberCircuit`, and `SlackLoop` indexed in NetBox global search.
- **Interactive splice editor** -- TypeScript/D3-based visual splice editor with drag-and-drop.
