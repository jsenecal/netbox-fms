# Splice Planning

## Overview

Splice planning in NetBox FMS provides a structured workflow for designing, reviewing, approving, and applying fiber splice configurations on closure devices. The workflow moves from initial design through an approval gate, with optional parallel planning across multiple projects, culminating in a batch apply operation that commits planned splices to the active network state.

The splice planning system follows a hierarchical model:

```mermaid
flowchart LR
    SP[SpliceProject] --> PLAN[SplicePlan]
    PLAN --> ENTRY[SplicePlanEntry]
    ENTRY --> |"fiber_a"| FP1[FrontPort A]
    ENTRY --> |"fiber_b"| FP2[FrontPort B]
    PLAN --> CCE[ClosureCableEntry]
    PLAN --> DIFF[Compute Diff]
    DIFF --> APPLY[Batch Apply]
    PLAN --> EXPORT[Export draw.io]
```

## Core Objects

### SpliceProject

A SpliceProject is a grouping container for related splice plans. It is used to organize plans by project, deployment phase, or any other logical boundary. For example, a campus fiber buildout might have one SpliceProject containing all splice plans for that deployment, while a maintenance window might use a separate project to group its rework plans.

### SplicePlan

A SplicePlan represents the intended splice configuration for a single closure device. Each plan links to a `dcim.Device` (the closure) and carries a status that governs its lifecycle. See [Splice Plan Lifecycle](#splice-plan-lifecycle) for the full state machine and allowed transitions.

A plan's entries are its *complete* desired state: any live splice the plan omits counts as a pending removal. A newly created plan therefore starts as a copy of the closure's current live state -- creating a plan on a live closure shows every existing splice as unchanged ("keep") until you deliberately change something. Fibers already claimed by another active plan, and live pairs on tubes not assigned to any tray, cannot be seeded and are left out of the new plan.

### SplicePlanEntry

A SplicePlanEntry maps one fiber to another within a splice plan. Each entry defines:

- **tray** -- the `dcim.Module` (splice tray) owning fiber A; the canonical tray for this entry.
- **fiber_a** -- a `dcim.FrontPort` representing one side of the splice.
- **fiber_b** -- a `dcim.FrontPort` representing the other side of the splice.
- **is_express** -- marks a fiber that passes through the closure without being physically spliced.
- **change_note** -- a required message describing why this entry was added or modified in the current editing session.

Both FrontPorts must belong to the plan's closure device, and the tray must match fiber A's parent module -- so fiber A must sit on a tray module (see [Preparing a Closure](#preparing-a-closure)). Fiber B may sit at device level while its buffer tube is not yet assigned to a tray; the diff groups such splices under a distinct **Unassigned tubes** warning bucket so the physically under-specified part of the plan stays visible.

Each entry corresponds to a single physical fiber splice. A plan typically contains many entries, one for every fiber pair that will be spliced at the closure.

Entries can only be added or removed while the plan is in **draft** status. Once a plan is submitted for approval, all entries are locked.

### ClosureCableEntry

A ClosureCableEntry manages cable gland and entrance assignments on closure devices. Each entry links a FiberCable to a specific entrance label on the closure, establishing which physical cable enters the closure at which port or gland position. This information is used during splice planning to identify which fibers are available at the closure and during draw.io export to label cable entrances on the diagram. A given FiberCable can be registered only once per closure, and a ClosureCableEntry must exist before that cable's buffer tubes can be assigned to trays.

### TrayProfile

A TrayProfile is an overlay on a `dcim.ModuleType` declaring it as splice hardware. It carries three attributes:

- **tray_role** -- either **Splice Tray** (holds splices; accepts tube assignments) or **Express Basket** (pass-through slack storage; does not accept tube assignments).
- **splice_capacity** -- the number of splice positions in the tray. Each position joins one A-side strand to one B-side strand, so a tray can physically hold twice this many strands. FMS counts positions; it never records which position a given splice occupies.
- **tube_capacity** -- the number of buffer tubes the tray can hold. Leave it blank when the tray sets no limit.

Modules installed in a closure are only treated as trays when their module type has a TrayProfile.

Capacity is advisory. Every tray reports its utilization as three counts against the profile -- tubes assigned, strands landed against twice the splice capacity, and live splices against the splice capacity -- on the closure's Fiber Overview tab, on Tube Assignment lists and detail pages, and in the visual splice editor. A tray past any of its limits is flagged **Over capacity** but nothing refuses the assignment, because over-filled trays happen in the field and the record should say so. Only auto-assignment declines to overfill a tray on its own.

### TubeAssignment

A TubeAssignment routes one BufferTube to one splice tray (a `dcim.Module`) inside a closure. Validation enforces that:

- the tray belongs to the closure device,
- the tray's module type has a TrayProfile with the **Splice Tray** role (express baskets are rejected),
- the tube's fiber cable has a ClosureCableEntry on the closure, and
- each tube is assigned to at most one tray per closure.

Deleting a ClosureCableEntry automatically removes that cable's TubeAssignments on the closure.

Assigning a tube to a tray also places the tube's strand front ports on
the tray module in NetBox (only the ports on the assignment's closure;
the far end is untouched). Changing the tray or tube moves the ports
accordingly, and deleting the assignment returns them to the device. If a
port already belongs to another module, the form lists the conflicts and
requires the "Confirm reassignment" checkbox (REST: `confirm_reassign`)
before overwriting. Splice state is read from front ports on tray
modules, so this placement is what makes applied splices visible.

Assignments created before this feature are not back-filled automatically: re-save an assignment (or change its tray) to sync its ports. Delete the tube assignment before deleting a tray module -- FrontPorts belong to the module once placed, so deleting the module deletes them.

---

## Preparing a Closure

Before a closure device can host splice plans, it needs its physical structure modeled. This mirrors the setup performed once per closure in the field:

1. **Create the closure device and its trays** in one step via **FMS > Add Splice Closure**: pick the device type and role, optionally a tenant, a splice tray module type and count, and optionally an express basket. The wizard creates the device with "Tray 1..N" (and "Basket 1..N") module bays and installed modules atomically. Prerequisite (once per hardware model): a `dcim.DeviceType` for the closure and tray `dcim.ModuleType`s marked with a **TrayProfile** (role and capacity). The closure can also be assembled manually from those same primitives.
2. **Terminate cables and provision ports.** Link each incoming cable's topology (see [Fiber Cables](fiber-cables.md#linking-cable-topology)) so every strand has a FrontPort on the closure. Splice plan entries require fiber A's FrontPort to belong to a tray module; splices touching ports still at device level are tracked, but flagged as **Unassigned tubes** until the tube is assigned.
3. **Register cable entrances.** Create a **ClosureCableEntry** per cable, recording its gland or entrance label.
4. **Assign tubes to trays.** Create **TubeAssignments** manually or use the auto-assign action on the closure's Fiber Overview tab, which pairs same-position tubes from different cables onto the same tray while capacity allows.

Once this structure exists, plans can be authored, reviewed, and applied against the closure.

---

## Splice Plan Lifecycle

### State Machine

Each SplicePlan moves through a defined set of statuses. The allowed transitions are:

```mermaid
stateDiagram-v2
    [*] --> draft : created
    draft --> pending_approval : submit
    pending_approval --> approved : approve
    pending_approval --> draft : reject
    pending_approval --> draft : withdraw
    approved --> draft : reopen (requires approve_spliceplan)
    approved --> archived : apply (requires approve_spliceplan)
    draft --> archived : discard
    pending_approval --> archived : discard
    approved --> archived : discard
```

### Status Descriptions

| Status               | Description                                                                                                              |
|----------------------|--------------------------------------------------------------------------------------------------------------------------|
| **draft**            | The plan is being authored. Entries can be freely added, modified, or removed. The visual editor is fully interactive.   |
| **pending_approval** | The plan has been submitted for review and is locked. `submitted_by` records the user who submitted it. No edits are permitted until the plan is approved, rejected, or withdrawn. |
| **approved**         | The plan has passed review and is eligible for batch apply. The plan is locked. An approver can send it back to draft (reopen) if further changes are required. |
| **archived**         | The plan is a read-only historical record. No transitions out of archived are permitted.                                 |

### Transitions

| Action       | From                  | To                 | Who can perform                                    |
|--------------|-----------------------|--------------------|----------------------------------------------------|
| submit       | draft                 | pending_approval   | Any user with edit access to the plan              |
| approve      | pending_approval      | approved           | User with `approve_spliceplan` permission          |
| reject       | pending_approval      | draft              | User with `approve_spliceplan` permission          |
| withdraw     | pending_approval      | draft              | The user recorded in `submitted_by`                |
| reopen       | approved              | draft              | User with `approve_spliceplan` permission          |
| apply        | approved              | archived           | User with `approve_spliceplan` permission          |
| discard      | draft, pending_approval, approved | archived | Any user with edit access to the plan        |

Archiving is irreversible. Use it to close out plans that will never be applied, rather than deleting them, so that the planning history is preserved.

---

## Multiple Plans per Closure

Multiple SpliceProjects (and their plans) can target the same closure device at the same time. This is intentional: different teams or work orders may need to plan changes to the same closure in parallel without waiting for each other to finish.

Each SplicePlan targets exactly one closure. When the closure's Pending Work tab is viewed, all approved plans for that closure are displayed together and their diffs are combined for the batch apply operation.

Because multiple plans can claim fibers on the same closure concurrently, fiber exclusivity rules prevent conflicting plans from being submitted.

---

## Fiber Exclusivity

A given FrontPort (fiber) may only appear in the entries of one non-archived plan per closure at any time. This prevents two plans from silently assigning the same physical fiber to different splices.

**Rule:** A FrontPort cannot be referenced (as `fiber_a` or `fiber_b`) in entries of two different plans that are both in `draft`, `pending_approval`, or `approved` status and that target the same closure.

Exclusivity is enforced in two places:

1. **Model validation** (`SplicePlanEntry.clean()`) -- raised when saving an entry that conflicts with an existing non-archived plan.
2. **API bulk operations** (`bulk_update_entries`) -- the same check is applied before any batch update is committed.

When a conflict is detected, the error message identifies the conflicting plan by name and status so the user can resolve the overlap before proceeding.

To resolve a conflict, either archive the competing plan or remove the conflicting entry from it.

---

## Approval Workflow

### The `approve_spliceplan` Permission

The `approve_spliceplan` permission controls who can act as an approver. Users with this permission can:

- Approve a plan (pending_approval -> approved)
- Reject a plan (pending_approval -> draft)
- Reopen an approved plan (approved -> draft)
- Apply an approved plan
- Insert a slack loop into a closure, which makes splices live without a plan
  (see [Inserting a Slack Loop into a Closure](fiber-cables.md#inserting-a-slack-loop-into-a-closure))

Assign this permission to leads, network engineers, or anyone responsible for validating splice designs before they are applied to the network.

### Submitting a Plan for Review

Once a plan in draft status is complete:

1. Open the plan's detail page.
2. Click **Submit for Approval**.
3. The plan transitions to `pending_approval` and is locked. Your username is recorded in `submitted_by`.

Reviewers are notified through normal NetBox change-log mechanisms; the plugin does not send external notifications.

### Approving or Rejecting

An approver opens the plan and chooses:

- **Approve** -- transitions the plan to `approved`. The plan is now eligible for batch apply.
- **Reject** -- transitions the plan back to `draft` with a comment. The original author can make changes and resubmit.

### Withdrawing a Submission

The user who submitted a plan (recorded in `submitted_by`) can withdraw it at any time while it is in `pending_approval`. Withdrawal returns the plan to `draft` without requiring approver action. This is useful when the submitter notices an error before review is complete.

---

## Required Changelog Messages

Every time entries are saved in the visual editor, a changelog message is required. This message is stored as the `change_note` field on each affected entry.

- The save confirmation modal will not proceed until a non-empty message is provided.
- The message should describe the reason for the change (e.g., "Corrected fiber assignments per updated reel map" or "Added fibers 13-24 for building C lateral").
- Changelog messages are displayed on the plan's apply page so reviewers and field technicians can understand what changed and why.

This requirement applies to all entry saves regardless of the plan's status, although entries can only be written while the plan is in draft.

---

## Applying Plans

Applying is gated by the approval workflow on every path: only plans in
`approved` status can be applied, and the acting user must hold the
`approve_spliceplan` permission. After a successful apply, the plan
automatically transitions to `archived` so the planning history is
preserved.

Applying always executes the **full plan-vs-live diff** -- every splice the
plan adds relative to the closure's current state is created and every
splice the plan omits is removed. It is not limited to the splices changed
in the most recent editing session.

### Batch Apply (Pending Work tab)

In the web interface, applying happens from the closure device's **Pending Work** tab.

1. Navigate to the closure device in NetBox.
2. Open the **Pending Work** tab.
3. All approved plans targeting that closure are listed, and their diffs are combined into a single consolidated view.
4. Click **Apply All** to commit the changes.

The Apply All action:

- Creates splice cables for all entries marked as added across all approved plans.
- Removes splice cables for all entries marked as removed.
- Leaves unchanged splices in place.
- Operates atomically: if any part of the operation fails, no changes are committed.

After a successful apply, the plans involved are transitioned to `archived` to preserve the historical record.

### API Apply (single plan)

A single approved plan can also be applied through the REST API:

```
POST /api/plugins/fms/splice-plans/{id}/apply/
```

The endpoint enforces the same gating as the Pending Work tab: the plan
must be `approved` (any other status returns HTTP 409 with an explanatory
message) and the requesting user must hold both `change_spliceplan` and
`approve_spliceplan` (HTTP 403 otherwise). On success the response reports
the number of splices added and removed, and the plan is archived.

### NetBox cable paths

Both apply paths rebuild NetBox's own cable paths through the spliced
ports, so an interface patched to a fiber end shows the far-end interface
in its Connection panel, `/trace/` and the API's connected endpoints.

Plans applied with earlier releases left those paths ending at the
closure. Repair them once with:

```
python manage.py repair_cable_paths [--dry-run]
```

It retraces every incomplete path that stops at a front port which has
since been cabled; `--dry-run` only counts them.

---

## Diff Computation

The `compute_diff()` method compares the planned splice state against the actual (currently applied) state of the closure. The diff produces three categories:

- **Added** -- splices that exist in the plan but not in the current configuration. These will be created when the plan is applied.
- **Removed** -- splices that exist in the current configuration but are absent from the plan. These will be deleted when the plan is applied.
- **Unchanged** -- splices that match between the plan and the current configuration. These require no action.

Running a diff before applying provides a clear summary of what will change, reducing the risk of unintended modifications. The diff is visible on both the plan detail page and the closure's Pending Work tab.

The computed diff is cached on the plan and refreshed whenever a plan entry, a splice or a port's tray changes, no matter whether the change was made in the visual editor, a form or the REST API. Viewing a plan never adds an entry to its change log.

The diff considers **every front port of the closure**, not only tray-mounted ones. Splices whose ports sit at device level -- their buffer tube is not assigned to any tray -- are grouped under a distinct **Unassigned tubes** bucket instead of a tray. Pending Work, the apply confirmation, and the draw.io export render this bucket as a warning group, so an operator can see the plan is physically under-specified before applying; the splices themselves are still created and removed like any other (a jumper between two front ports needs no tray). In the diff API payload the bucket appears under the key `0`, which no real tray can occupy.

Bootstrapping a plan from the closure's live state -- done automatically when a plan is created, and available on demand via import-from-device -- anchors each imported entry on a tray-mounted port. The import is an idempotent sync: pairs the plan's entries already cover are skipped, so running it on a seeded plan only picks up live splices the plan does not know about yet (for example, splices made out-of-band after the plan was created). Live splices whose ports both sit at device level cannot become entries -- an entry requires a tray -- so the import skips them and reports the skipped count. Pairs touching a fiber already claimed by another active plan are also skipped and reported separately, since fiber exclusivity reserves them for that plan.

---

## Visual Editor

The visual editor is the primary interface for authoring splice plan entries. Its behavior depends on the current plan status.

### Draft Plans (Editable)

When the plan is in `draft` status the editor is fully interactive:

- Drag fiber endpoints to create or reassign splices.
- Click an existing splice line to remove it.
- Click **Save** to open the confirmation modal, enter a required changelog message, and commit the entries.
- Click **Save & Submit for approval** (in the Save button's dropdown) to commit the entries and transition the plan to `pending_approval` in one step. The editor then switches to read-only mode; applying still happens later, from the approved plan or the closure's Pending Work tab.

### Non-Draft Plans (Read-only)

When the plan is in `pending_approval`, `approved`, or `archived` status, the editor switches to read-only mode. No drag-and-drop interactions are available. This prevents accidental edits to plans that are under review or have been approved.

### Ghost Lines (Concurrent Plan Visibility)

When other non-archived plans claim fibers on the same closure, the editor renders those fiber assignments as grey dashed lines ("ghost lines"). Ghost lines are not interactive and cannot be selected or modified. Hovering over a ghost line shows a tooltip identifying which plan has claimed that fiber.

Ghost lines allow a planner to see the full fiber utilization picture for the closure -- including work in progress by other teams -- without exposing the details of competing plans in an editable form.

---

## Draw.io Export

The `generate_drawio()` function creates an mxGraph XML file suitable for opening in draw.io or diagrams.net. The export includes:

- **Per-tray pages** -- each splice tray in the closure is rendered as a separate page in the diagram. Splices on tubes not assigned to any tray get their own **Unassigned tubes** page, flagged as an inconsistency in its header.
- **Two columns** -- spliced fibers face each other with a line between them; the tray's unspliced fibers are listed below. A splice between two trays is drawn on both pages, and the fiber on the other tray is labeled with that tray.
- **Strand colors** -- each fiber is filled with the color stored on its strand, at either end of the cable. A port without a strand is grey.
- **Diff annotations** -- a dashed green line is a splice to add, a dashed red line a splice to remove, and a solid black line a splice that is already in place.

The exported file can be shared with field technicians, attached to work orders, or archived alongside the splice plan for documentation purposes.
