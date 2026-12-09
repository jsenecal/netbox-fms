# Fiber Cables

A **FiberCable** is an instance of a [FiberCableType](fiber-cable-types.md),
linked one-to-one with a NetBox `dcim.Cable`. When you create a FiberCable, the
plugin automatically instantiates all internal components -- BufferTubes,
Ribbons, FiberStrands, and CableElements -- based on the type's templates. You
never need to create strands or tubes by hand.

---

## Creating a Fiber Cable

1. **Ensure a `dcim.Cable` exists.** The cable must already be created in
   NetBox between two devices -- typically splice closures or other
   fiber-terminating devices. FiberCable does not create the underlying cable
   record -- it wraps one.

2. **Navigate to FMS > Fiber Cables > Add.**

3. **Select the FiberCableType.** Choose the cable type that matches the
   physical cable being installed. The type determines how many tubes, ribbons,
   and strands will be created.

4. **Link to the existing `dcim.Cable`.** Select the cable record from the
   dropdown. Each `dcim.Cable` can be associated with at most one FiberCable.

5. **Save.** On save, the plugin runs auto-instantiation and creates the full
   internal component hierarchy. No further action is needed to populate
   strands.

---

## Glass length

Each FiberCable exposes a derived `glass_length` property:

```
glass_length = cable.length * (1 + fiber_cable_type.twist_factor_ratio)
```

The result follows the underlying `dcim.Cable.length_unit`. It returns `None`
when either operand is missing -- if the cable type has no twist-factor spec, or
the cable record has no length.

This is the right value to compare against an OTDR trace, since OTDR distances
measure through the glass and not along the sheath. Field-measured pull lengths
remain `cable.length` (sheath distance).

`glass_length` is exposed on the FiberCable detail page, the REST API, and
GraphQL. There is no dedicated database column -- the value is recomputed on
read whenever the cable type's `twist_factor_ratio` changes.

## Sheath Marks and Installer

A FiberCable carries optional metadata about how it was installed and where
its sheath markings start and end:

| Field | Description |
|-------|-------------|
| **Start mark** | Sheath distance mark at the A-end of the cable. Read in the cable type's [`mark_unit`](fiber-cable-types.md#fields-reference). |
| **End mark** | Sheath distance mark at the B-end of the cable. Same unit. |
| **Installed by** | `tenancy.Tenant` representing the contractor or workforce that physically installed this cable. Distinct from `dcim.Cable.tenant` (the served customer / asset owner). |

Both sheath marks are optional. They are useful as an absolute reference frame
for slack loops, which record positions inside this same mark interval. When
set, `FiberCable.save()` swaps `start_mark` and `end_mark` if they are
inverted, so the pair always represents a forward interval.

Sheath marks can only be set on cables whose type declares a `mark_unit`. If
the cable type has no sheath markings (some short tight-buffer products do
not), the marks must be left blank. `clean()` enforces this.

---

## Auto-Instantiation

When a FiberCable is saved for the first time, the `_instantiate_components()`
method reads the associated FiberCableType's templates and creates instance-level
components. The exact components depend on the
[construction case](concepts.md#four-construction-cases):

### BufferTubes

One **BufferTube** is created for each **BufferTubeTemplate** on the type. Each
tube receives a position number and an EIA-598 color matching its position within
the cable.

### Ribbons

**Ribbons** are created in two scenarios:

- **Ribbon-in-tube** -- when a BufferTubeTemplate has RibbonTemplate children,
  a Ribbon is created inside each BufferTube for each RibbonTemplate.
- **Central-core ribbon** -- when RibbonTemplates are attached directly to the
  FiberCableType (with no tubes), Ribbons are created at the cable level.

### FiberStrands

**FiberStrands** are the individual optical fibers. They are created inside
their parent container (tube, ribbon, or cable) and automatically assigned
[EIA-598 colors](concepts.md#eia-598-color-code) based on their position within
that container. The color sequence cycles every 12 fibers.

Each strand receives a globally unique `position` number across the entire
cable, ensuring unambiguous identification regardless of the construction style.

### CableElements

**CableElements** represent non-fiber components such as strength members,
ripcords, or armor. One CableElement is created for each CableElementTemplate
on the type.

---

## Viewing Internal Structure

The FiberCable detail page displays the full component hierarchy. For a
loose-tube cable, this shows:

```
FiberCable
 +-- BufferTube 1 (Blue)
 |    +-- FiberStrand 1 (Blue)
 |    +-- FiberStrand 2 (Orange)
 |    +-- ...
 +-- BufferTube 2 (Orange)
 |    +-- FiberStrand 13 (Blue)
 |    +-- ...
 +-- CableElement: Strength Member
```

For ribbon-in-tube cables, Ribbons appear as an intermediate level between
tubes and strands. For central-core ribbon cables, Ribbons appear directly
under the FiberCable. For tight-buffer cables, FiberStrands attach directly to
the cable with no intermediate containers.

---

## EIA-598 Color Assignment

All FiberStrands and BufferTubes receive colors automatically using the TIA/EIA-598
standard. Colors are determined by position within the parent container, not by
the strand's global position. This means fiber 1 in every tube is always Blue,
fiber 2 is always Orange, and so on.

For a full color table and details on the cycling behavior, see
[Core Concepts: EIA-598 Color Code](concepts.md#eia-598-color-code).

---

## Creating a Cable from a Closure

The **Add Cable** button on a closure's **Fiber Overview** tab launches a
three-step wizard that creates everything at once: the `dcim.Cable`, the
FiberCable and its internal structure, per-container RearPorts (one per
buffer tube or ribbon) and per-strand FrontPorts on *both* end devices
-- named per the write-once scheme in [Port Naming](port-naming.md) --
the cable terminations (with the
connector/position data the trace engine needs), the cable profile, and a
blank ClosureCableEntry at each closure.

This is the supported path for greenfield cables -- closures that do not
have ports yet. NetBox itself refuses to create a cable without both end
terminations, so the wizard is the only UI route from two bare closures to
a connected fiber cable.

Requires the `netbox_fms.add_fibercable`, `dcim.add_cable`,
`dcim.add_rearport`, and `dcim.add_frontport` permissions.

## Linking Cable Topology

The `link_cable_topology()` service automates the creation of a FiberCable and
its associated port infrastructure on termination devices. It is designed for
scenarios where you want to go from a bare `dcim.Cable` to a fully modeled
fiber plant in a single operation. With the Add Cable wizard covering
greenfield creation, Link Topology's role is the adopt case: cables that
already terminate on existing rear ports at the closure.

### What It Does

1. **Creates the FiberCable** from the specified `dcim.Cable` and
   FiberCableType, triggering auto-instantiation of all internal components.

2. **Adopts or creates FrontPorts** on the termination device. If the device
   already has RearPorts terminated by the cable, the service detects them and
   maps existing FrontPorts to strands. If no ports exist, it creates new
   RearPorts and FrontPorts.

3. **Creates PortMappings** connecting each FrontPort to its parent RearPort,
   establishing the internal wiring that NetBox's cable trace algorithm uses to
   follow a signal through the device.

4. **Sets the cable profile** on the `dcim.Cable` automatically. The profile is
   determined by the FiberCableType's strand count and registered in the custom
   cable profile system.

5. **Numbers the connectors** of the adopted rear ports in strand order: the
   rear port holding the lowest strand position becomes connector 1, whatever
   the ports are named. The trace engine pairs connector N with connector N
   across the cable, so a cable end landing on several rear ports (an ODF with
   one rear port per tube, say) traces to the right tube at the far end once
   both ends are linked.

### Adopt vs. Greenfield

The service handles two paths:

- **Greenfield** -- no existing ports on the device for this cable. The service
  creates one RearPort per container -- buffer tube for loose-tube fibers,
  ribbon for ribbon fibers, or a single RearPort for a containerless cable --
  then creates a FrontPort and PortMapping for every strand.

- **Adopt** -- the device already has RearPorts terminated by this cable. The
  service proposes a mapping between existing FrontPorts and strand positions.
  If the mapping has not been confirmed, it raises a `NeedsMappingConfirmation`
  exception with the proposed mapping so the caller can review and approve it.
  Once confirmed, the adopted ports keep their names and their existing
  rear-port structure: they were designed with the panel or module, and
  nothing in FMS depends on a port's name (see
  [Port Naming](port-naming.md#which-ports-fms-renames)).

---

## Inserting a Slack Loop into a Closure

**Insert into Splice Closure** on a slack loop's page cuts the cable at the
loop and joins the two halves in a closure. Pick the closure and, for each
half, the closure rear ports it lands on; together they must map exactly one
front port per strand.

What it does, in one transaction:

- **The original record is the A-side half.** The Cable and FiberCable keep
  their A end and move their B end to the closure, so the change log, circuit
  history and everything else attached to the record stay with it. A new
  Cable and FiberCable of the same type run from the closure to the old B-end
  device and take over its ports, gland entry and tube assignments there.
- **The loop is the cut.** The A half ends at the loop's start mark and the B
  half begins at its end mark. When the cable has a start mark, both halves
  also get a length. The slack loop is consumed.
- **The splices are live.** Every strand is spliced straight through to its
  counterpart, and NetBox cable paths trace across the closure immediately.
  A new **archived** splice plan records the joints; positions listed under
  *Express Strand Positions* are flagged express on its entries. A splice
  whose ports are both outside any tray cannot be recorded and is reported in
  a warning.
- **What hangs off the cable follows the halves.** Other slack loops go to the
  half their marks lie on. Open faults go to the half they lie on, by their
  distance, else their mark, else the end closure they sit at: a fault that
  moves to the B half has its strands re-mapped by position and its distance
  re-based to the new A end, and its OTDR evidence is left as shot. A fault
  that cannot be placed stays on the original record. With netbox-pathways,
  the route segments past the closure move to the B half (rows are moved, so
  lashing and comments are kept) and both routes are renumbered.
- **Circuits riding the cable are authorized** to follow the new hops; see
  [Authorized changes](fiber-circuits.md#authorized-changes).

The insertion is refused, with every reason listed and nothing written, when:

- a strand of the cable is not linked to a port at both ends;
- the closure already terminates the cable, or the chosen rear ports are not
  on it or do not map one port per strand;
- the closure has a splice plan that is not archived (import the live state
  into that plan or archive it first: the new live splices would contradict
  it);
- the loop's marks lie outside the cable's marks;
- the closure cannot be placed on the cable's route. The closure sits on the
  route where its location (or a parent location) is a pathways structure at
  exactly one boundary between two segments. Otherwise choose the place under
  **Route split**: before or after a segment, or inside one, in which case
  that segment stays with the A half and the B half gets a copy of it.

Permissions: `change` on the fiber cable; `add` on cables, rear ports, front
ports (dcim) and fiber cables; `approve_spliceplan`, because the splices go
live without a plan review; and `delete` on the slack loop. The closure
choices are limited to devices you may change.

---

## Cable Profiles

NetBox's built-in cable profiles cap at 16 positions (`Single1C16P`). Fiber
cables commonly exceed this limit. NetBox FMS registers custom cable profiles
for standard fiber strand counts:

| Profile Key | Positions | Typical Use |
|-------------|-----------|-------------|
| `single-1c24p` | 24 | 2 tubes x 12F |
| `single-1c48p` | 48 | 4 tubes x 12F |
| `single-1c72p` | 72 | 6 tubes x 12F |
| `single-1c96p` | 96 | 8 tubes x 12F |
| `single-1c144p` | 144 | 12 tubes x 12F |
| `single-1c216p` | 216 | 18 tubes x 12F |
| `single-1c288p` | 288 | 24 tubes x 12F |
| `single-1c432p` | 432 | 18 tubes x 24F |

Trunk cable profiles (multi-connector) are also registered for common
configurations such as 2C12P, 4C12P, 6C12P, and others.

These profiles are registered at plugin startup and integrate with NetBox's
cable trace algorithm, allowing it to route signals at the individual strand
level through high-density fiber cables.

For the complete profile registry, see
[Cable Profiles](../reference/cable-profiles.md).
