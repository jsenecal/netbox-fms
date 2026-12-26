# Fiber Circuits

A **FiberCircuit** is the end-to-end logical service that runs over your
fiber plant. Where a `dcim.Cable` represents one physical span, a fiber
circuit ties together all of the spans, splices, and ports that carry one
service from origin to destination. Circuits are first-class NetBox objects
with their own status lifecycle, REST API, change log, and search index.

Circuits do not trace or store paths themselves. A background
[path analysis](path-analysis.md) derives every fiber path from the plant,
and a circuit **assigns** analyzed paths. The circuit subsystem has three
responsibilities:

1. **Assignment.** Pick analyzed paths for a circuit (wizard, "Assign fibers"
   action, or API).
2. **Change detection.** When the plant changes under an assigned path, mark
   the circuit broken until the new route is authorized or acknowledged.
3. **Protection.** Prevent anything on an active assignment from being
   deleted out from under the service.

---

## Data model

```mermaid
erDiagram
    FiberCircuit ||--o{ FiberCircuitPath : "has (assignments)"
    FiberCircuitPath }o--|| FiberStrandPath : assigns
    FiberStrandPath ||--o{ FiberStrandPathHop : has
    FiberStrandPathHop }o--o| FiberStrand : strand
    FiberStrandPathHop }o--o| Cable : "cable (dcim)"
    FiberStrandPathHop }o--o| Circuit : "provider circuit (circuits)"
```

### FiberCircuit

The top-level service object.

| Field           | Type                   | Notes                                                              |
| --------------- | ---------------------- | ------------------------------------------------------------------ |
| `name`          | char(200)              | Display name, required                                             |
| `cid`           | char(200)              | External circuit identifier (work order, internal CID, etc.)       |
| `status`        | choice                 | `planned`, `staged`, `active`, `decommissioned`                    |
| `description`   | text                   | Free-form description                                              |
| `strand_count`  | positive int           | Number of paths the circuit may assign                             |
| `tenant`        | FK -> `tenancy.Tenant` | Optional tenant attribution                                        |
| `is_broken`     | bool (read-only)       | True while any active assignment is broken                         |
| `comments`      | text                   | Long-form notes                                                    |

### FiberCircuitPath (an assignment)

One circuit's use of one analyzed path. Assignments are created only by
assigning (see below) and deleted to unassign.

| Field                  | Notes                                                                                   |
| ---------------------- | --------------------------------------------------------------------------------------- |
| `circuit`, `position`  | Owning circuit and 1-indexed order; unique together                                     |
| `strand_path`          | The analyzed path (`FiberStrandPath`)                                                   |
| `active`               | False once the circuit is decommissioned                                                |
| `assigned_hops`        | Snapshot of the path's hops taken at assignment (updated by acknowledging or authorizing) |
| `delivered_incomplete` | The path was assigned although not terminated at both ends                              |
| `is_broken`, `broken_reason` | See "Broken circuits"                                                             |
| `wavelength_nm`, `actual_loss_db` | Measured loss and its wavelength; the only fields editable after assignment  |

A path can have at most one active assignment.

---

## Status lifecycle

| Status           | Meaning                                                                          |
| ---------------- | -------------------------------------------------------------------------------- |
| `planned`        | Circuit has been designed but not yet staged. Its assignments protect their plant. Proposed (planned) plant may be assigned. |
| `staged`         | Circuit is ready for cutover; pre-deployment activities are in progress.         |
| `active`         | Circuit is live and carrying traffic.                                            |
| `decommissioned` | Circuit is no longer in service. Assignments are deactivated and stop protecting. |

There is no enforced state machine; any transition is permitted, with the
side effects described under "Decommissioning".

---

## Assigning fibers

There are three entry points, all using the same picker.

**Circuit wizard** (the Circuit Wizard button on the Fiber Circuits list). Creates the circuit and assigns
its paths in one transaction.

**"Assign fibers" action** on a circuit's page. The same picker for an
existing circuit.

**API:**

```
POST /api/plugins/fms/fiber-circuits/{id}/assign/
{"strand_paths": [101, 102], "allow_incomplete": false}
-> 201 [ {assignment}, {assignment} ]
```

`strand_paths` is the ordered list of `fiber-strand-paths` ids; each becomes
one assignment, in that order. A refusal is HTTP 400 with the problems listed
under `strand_paths`, and nothing is assigned.

### The picker

The picker offers **groups** of paths: as many paths as the circuit still
needs (the strand count), all on one route. Filters:

- **Ends at** -- devices the path must end on.
- **Must pass through** -- an ordered device list.
- **Avoid devices, cables, sites, tenants** -- exclude any path touching them.
- **Allow incomplete paths** -- also offer paths not terminated at both ends
  (for example a hand-off to another owner in a shared structure). Such
  assignments are flagged `delivered_incomplete`.

Groups are ranked by contiguity first (adjacent strands in the same buffer
tube on every cable of the route), then clean before damaged (a group crossing
a cable with an open [fault](fiber-faults.md) carries a "crosses a damaged
cable" badge), then fewer hops, then lowest strand position. Defective paths
are never offered; proposed paths only when the
circuit's status is `planned`. Paths already assigned are not offered.

### Rules

An assignment is refused when:

- the circuit is decommissioned;
- it would exceed the circuit's `strand_count`;
- a path already has an active assignment (one active assignment per path);
- a path is not terminated at both ends and `allow_incomplete` is off;
- a path is listed twice.

### Permissions

Assigning (UI and API) needs `change` on the circuit plus `add` on fiber
circuit paths, and honors object-permission constraints on both.
Acknowledging a route needs `change` on the circuit and `change` on the
broken assignments. Creating a circuit through the wizard also needs `add` on
fiber circuits.

---

## Broken circuits

Whenever the analysis re-walks a path with an active assignment, it compares
the path's hops with `assigned_hops`. **Any** difference -- a hop lost, added
or replaced, complete path or not -- marks the assignment broken:

| `broken_reason` | Meaning                                                  |
| --------------- | -------------------------------------------------------- |
| `hops_changed`  | The path still exists but follows different hops         |
| `path_lost`     | The path has no hops left (its strands or cables are gone) |
| `faulted`       | The path crosses a fiber with an open [fault](fiber-faults.md) |

`FiberCircuit.is_broken` is true while any active assignment is broken. It is
a real field on the circuit, saved with a change-log entry only when it
flips, so NetBox event rules, webhooks and notifications can react to the
transition (see [Notifications](#notifications) below).

A `faulted` assignment is not cleared by acknowledging the route. Resolving
the fault heals it automatically on the next analysis.

### What changed

While a circuit has a broken assignment, its page shows a **Route changes**
panel: for each broken assignment the reason, and the hops it was assigned
on lined up against the hops of its path now. The assignment's own page
shows the same panel for that assignment.

| Mark      | Meaning                                                      |
| --------- | ------------------------------------------------------------ |
| Unchanged | The hop is on both sides                                     |
| Changed   | A different strand, cable or provider circuit took its place |
| Added     | The path crosses a hop it did not cross when assigned        |
| Removed   | The assigned hop is no longer on the path                    |

A lost path shows every assigned hop as removed. A faulted path usually
shows no hop change: the fault is the reason. Where acknowledging will not
clear the assignment (a faulted or lost path), the panel says so.

The assigned side is a snapshot, so it can name plant that has since been
removed; such a hop reads as its type and id followed by "(deleted)". A hop
you may not view reads "Hidden".

### Banner on the plant

A broken circuit is announced where the plant is looked at, not only on the
circuit page. A red banner at the top of the page names each broken circuit
and links to it on:

- the fiber strands on its route,
- their fiber cables and the NetBox cables behind them, and plain cables
  crossed as hops,
- every device on the route: where a strand lands, where a plain cable
  terminates and where the path ends. On a device the banner shows on every
  tab.

The route is the path's current hops together with the hops the circuit was
assigned on. Plant that dropped out of a changed path, and all the plant of
a lost path, keep the banner until the route is acknowledged or the path is
unassigned: that plant is usually where the cut is.

Only circuits you may view are named. Decommissioned circuits and inactive
assignments raise no banner.

Lists of assignments -- the **Fiber Circuits** tab of a cable, the
assignment list, the assignments of a fiber path -- show each assignment's
state as a **Healthy**, **Broken** or **Inactive** badge. Hover a **Broken**
badge for the reason.

### Notifications

The plugin does not send notifications of its own. Whatever changes a
circuit's assignments -- the analysis, acknowledging a route, unassigning a
path, decommissioning -- saves the circuit for `is_broken` only when the flag
flips: not once per broken assignment and not on every analysis run. NetBox's
own notification features therefore see one event when the circuit breaks and
one when it clears. A flip found by the analysis job is
logged as the user who ran the job, or as the `analysis_username` service
user (see [Configuration](../getting-started/configuration.md)).

**Subscribing.** A user who clicks **Subscribe** on a circuit's page gets a
NetBox notification when it breaks and when it clears. The notification is
NetBox's generic "updated" one: it does not say which way the circuit
flipped, and any other edit of the circuit sends the same notification.
NetBox keeps one notification per user and object, so a newer one replaces
an older one.

**Event rules.** To notify a team about the transition only, create an event
rule under **Operations > Integrations > Event Rules**:

| Field        | Value                                                    |
| ------------ | -------------------------------------------------------- |
| Object types | Fiber circuit                                            |
| Event types  | Object updated                                           |
| Conditions   | See below                                                |
| Action type  | Notification, with the notification group to tell        |

Conditions for "the circuit broke":

```json
{
  "and": [
    {"attr": "is_broken", "op": "changed"},
    {"attr": "is_broken", "value": true}
  ]
}
```

For "the circuit cleared", create a second rule with the same settings and
`"value": false`. Each rule fires once per flip and stays silent for every
other edit of the circuit. Use the **Webhook** or **Script** action type
instead to page someone or open a ticket; the payload's `data` is the circuit
as the REST API returns it. See NetBox's documentation on
[event rules](https://netboxlabs.com/docs/netbox/features/event-rules/) and
[conditions](https://netboxlabs.com/docs/netbox/reference/conditions/).

### Authorized changes

A **RouteChangeAuthorization** records that an approved change may re-route a
circuit. When the analysis finds the circuit's hops changed and an
authorization exists, and the first and last strand hops are unchanged (same
end strands on the same devices), it accepts the new hops as the assignment,
keeps the circuit healthy, and consumes the authorization. Today only
**slack-loop insertion** into a closure writes one, for the circuits riding
the cut cable; its source is the archived splice plan that records the new
splices. Splice plan authorization is future work. Authorizations are
change-logged, so one written in a branch reaches main
[with the merge](branching.md).

!!! note
    The cut cable's B half is a new cable with new strands. A circuit whose
    path begins or ends on the cut cable can therefore have a different end
    strand after the insertion, and a path made of the cut cable alone
    always does. Such a circuit stays broken (`hops_changed`) and needs
    acknowledging.

### Acknowledging

Anything not authorized stays broken until a user accepts the new route.
The [Route changes](#what-changed) panel on the circuit's page shows what
accepting means: the current hops of each broken assignment replace its
assigned hops. Then **Acknowledge route** on the circuit's page, or

```
POST /api/plugins/fms/fiber-circuits/{id}/acknowledge-route/
-> {"acknowledged": 2, "is_broken": false}
```

Acknowledging sets each broken assignment's `assigned_hops` to the current
hops and clears the flags. It does not recover a `path_lost` assignment
whose path has no hops: that assignment is skipped and stays broken (and so
does the circuit), and `acknowledged` counts only the assignments accepted.
Unassign it (delete the assignment) and assign a current path instead.
Unassigning the last broken assignment clears the circuit right away, without
waiting for the next analysis.

---

## Decommissioning

Setting a circuit to `decommissioned` deactivates its assignments (`active`
becomes false), so nothing they cover is protected any more and the paths can
be assigned to other circuits. A broken circuit is cleared, since no active
assignment is left to hold it broken. Moving the circuit back out of
`decommissioned` reactivates its assignments and re-evaluates them against
the current plant (the circuit may come back broken). Reactivation is refused
while another circuit has since assigned one of the paths.

Unassigning a single path is deleting its assignment.

---

## Provider spans

Leased dark fiber often rides a provider's circuit between two meet-me
rooms. Model that span as a core `circuits.Circuit` with two terminations,
and cable your trunk rear ports to the terminations like any other cable
end:

```
RearPort -> Cable -> CircuitTermination (A)
                        [Circuit DF-001, Provider X]
RearPort <- Cable <- CircuitTermination (Z)
```

The analysis crosses the circuit as a single opaque hop and keeps walking on
the far side. Back-to-back circuits chain. The intent is deliberately narrow:
**document that a fiber circuit crosses a provider circuit, not the provider's
infrastructure.**

Each `FiberCircuit` maintains an automatically synced `provider_circuits`
relation from the hops of its active assignments (never edited by hand):

```bash
# All fiber circuits riding any circuit of provider 7
GET /api/plugins/fms/fiber-circuits/?provider_id=7

# All fiber circuits riding core circuit 42
GET /api/plugins/fms/fiber-circuits/?provider_circuit_id=42

# Same question through the protecting endpoint
GET /api/plugins/fms/fiber-circuits/protecting/?provider_circuit=42
```

The provider span contributes no calculated loss; record measured end-to-end
loss in `actual_loss_db`.

---

## Loss budgets

Each assignment carries:

- **`calculated_loss_db`**: read-only, computed over the strand hops of the
  assigned path from each FiberCableType's per-wavelength attenuation specs
  (dB/km) and each cable's `glass_length`. It is a list of
  `[wavelength_nm, loss_db]` pairs, one per wavelength the specs cover.
- **`actual_loss_db`**: the measured value from OTDR or power meter testing.
  Requires `wavelength_nm`.

Compare planned against measured loss to spot bad splices or damaged fiber,
or to validate the circuit against receiver sensitivity. Provider spans and
plain-cable hops add no calculated loss.

---

## Circuit protection

Protection stops you from breaking a live service while modifying NetBox. An
object is protected while it is part of an **active** assignment. Deletion is
refused (`ProtectedError`, or an error message in the UI) for:

- a **strand** that is a hop of an active assignment;
- a **cable** that is a hop, or carries a strand that is a hop;
- a **cable between two front ports** of the route: a patch cord between two
  panels, or the splice jumper between two tray ports;
- a **provider circuit** that is a hop;
- a **front port** that is an end of an active assignment, that has such a
  strand landed on it, or that sits on either end of a patch cord or jumper
  of the route (this also stops a device delete that would cascade into
  one);
- a **rear port** behind any of those front ports.

Two limits are deliberate:

- The cord from a path end onto an equipment interface is not part of the
  route and is not protected. The end port itself is.
- Protection refuses deletion only. Moving a protected cable to other ports
  is allowed; the next analysis sees the changed route and marks the
  assignment broken.

An unassigned path never blocks deletion; the next analysis simply updates
or removes it. Splice plans touching protected fibers cannot be applied:
`/api/plugins/fms/splice-plans/{id}/bulk-update/` returns HTTP 409 listing
the conflicting circuit names, and the closure Pending Work tab shows the
same. Applying a plan is refused the same way (HTTP 409 from
`/api/plugins/fms/splice-plans/{id}/apply/`) when it would delete a jumper or
patch cord of an active assignment, including a live splice the plan leaves
out; nothing is applied.

Protection also applies inside a netbox-branching branch, by the assignments
of that branch: see [Working in Branches](branching.md).

### The protecting endpoint

`/api/plugins/fms/fiber-circuits/protecting/` answers "which circuits would be
affected" for dashboards and pre-flight checks. It understands six reference
types: `cable`, `fiber_strand`, `provider_circuit`, `front_port`, `rear_port`
and `splice_entry`. `rear_port` and `splice_entry` resolve through the front
ports of the assignments.

**GET** takes reference IDs as query parameters -- comma-separated
(`?cable=42,43`), repeated (`?cable=42&cable=43`), or both -- and returns a
flat list of the circuits that reference any of them:

```
GET /api/plugins/fms/fiber-circuits/protecting/?cable=42,43&front_port=7
-> [ {circuit}, {circuit}, ... ]
```

**POST** is the bulk maintenance-impact interface. The body maps reference
types to ID lists, with no practical limit on set size. The response carries
the deduplicated affected circuits once, in `results`, plus a `by_reference`
breakdown mapping every input ID to the IDs of the circuits it affects --
references that touch no circuit map to an empty list:

```
POST /api/plugins/fms/fiber-circuits/protecting/
{"cable": [42, 43, 44], "front_port": [7]}
->
{
  "results": [ {circuit 10}, {circuit 11} ],
  "by_reference": {
    "cable": {"42": [10], "43": [10, 11], "44": []},
    "front_port": {"7": [11]}
  }
}
```

Unknown reference types, non-list values, and non-integer IDs return HTTP 400
naming the offending key. Although POST is normally a write verb, here it is
a pure read: it requires `view_fibercircuit` (not `add`), object-level
constraints filter both `results` and `by_reference`, and read-only API tokens
may call it.

---

## Common workflows

### Provision a new dark-fiber circuit between two POPs

1. Make sure the plant is modeled (cables, closures, splices). The analysis
   picks up changes within the batching window; check **FMS > Path Analysis >
   Fiber Paths** to see the derived paths.
2. Use the Circuit Wizard button on the Fiber Circuits list, enter the circuit details and strand
   count, set the ends (and any must-pass-through or avoid filters), and
   choose the top-ranked group.
3. The circuit and its assignments are created together.

For an existing circuit, use **Assign fibers** on its page or the `assign`
API action.

### Cut a circuit over to a new path

1. Create the new circuit and assign its paths. Its status is `planned`, so
   it protects its plant immediately and may use proposed plant.
2. Check the assigned paths on the new circuit's page.
3. Decommission the old circuit. Its assignments deactivate, freeing its
   paths.
4. Set the new circuit to `active`.

### Recover from a broken circuit

1. Find broken circuits (the `is_broken` field on the API, a
   [notification](#notifications) from a subscription or an event rule, or
   the [banner](#banner-on-the-plant) on a cable, strand or device of the
   route).
2. Open the circuit; the [Route changes](#what-changed) panel shows each
   broken assignment's reason and which hops were added, removed or changed.
3. If the change is expected, **Acknowledge route**. If a path was lost,
   unassign it and assign a current path. The circuit clears as soon as its
   last broken assignment is acknowledged or unassigned.

### Inventory all circuits affected by a planned outage

For a few resources, the GET form returns a standard fiber-circuit list:

```bash
curl -s -H "Authorization: Token $TOKEN" \
  "$NETBOX_URL/api/plugins/fms/fiber-circuits/protecting/?cable=42,43,44"
```

For a real maintenance event, POST the whole set at once and read the
combined impact from a single response:

```bash
curl -s -X POST -H "Authorization: Token $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"cable": [42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53]}' \
  "$NETBOX_URL/api/plugins/fms/fiber-circuits/protecting/"
```

`results` is the deduplicated circuit list for the notification;
`by_reference` tells you which input cable drives which impact, and which
cables in the window carry nothing.
