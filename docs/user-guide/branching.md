# Working in Branches

[netbox-branching](https://github.com/netboxlabs/netbox-branching) is an
optional companion. With it installed, fiber plant can be planned in a branch
and merged into main. The plugin does not need it and behaves the same without
it.

## What a merge carries over

netbox-branching merges by replaying the change log of the branch, one change
at a time. Everything the plugin writes for you is therefore logged, also what
it writes in bulk: the strands and cable elements of a new fiber cable, the
strands linked to ports, port names and labels, the profile and connector
numbers set when a cable is linked, the entries of an imported or as-built
splice plan, and the records a cable cut hands over to the new piece.

The bulk functions of `netbox_fms.bulk` and `netbox_fms.services` take a
`notify=False` argument for initial data loads. It skips the change log, so do
not use it inside a branch: rows written that way never reach main.

Linking an existing cable inside a branch replaces its cable terminations with
new ones on the same ports, because the merge of a changed cable profile would
otherwise renumber them in main.

Circuits riding a cable that a slack-loop insertion cuts in a branch are
authorized to change route. The authorization is merged with the cut, so main
accepts the new route when it analyzes it.

Use the default (iterative) merge strategy. The squash strategy folds all
changes of an object into one, and two connectors of a cable that swapped
numbers can then not be written one after the other.

## Path analysis, protection and broken circuits

[Path analysis](path-analysis.md) runs on main only. Its tables have no copy
in a branch, and nothing done in a branch changes them before the merge.
Inside a branch this means:

- **Nothing is analyzed.** Plant changes are not queued. New plant has no
  fiber paths, so it cannot be assigned to a circuit until it is merged.
- **Assignment protection stays on.** A cable, strand or port that carries an
  active assignment cannot be deleted, just as in main. The assignments are
  the branch's own, the routes are those main knows: to retire such plant in
  a branch, delete the assignment or decommission the circuit there first.
- **Broken circuits are not detected**, and the banner on their route is not
  shown.
- **Fiber paths, path anomalies and the analysis queue show main**, and say
  so. So do the trace and calculated loss of an assignment.
- **The picker offers main's paths**, without those the branch assigned
  already and those running over plant the branch deleted.

A path that is assigned in an open branch is kept in main even when its plant
goes, so that the assignment can still be merged. After a merge or revert that
touched fiber plant, cabling or circuits, the plugin schedules a full
reconcile. It marks a merged assignment broken when main changed the path in
the meantime.

## Sync, merge and revert

Rules that stop a user from breaking plant by accident do not apply while a
sync, merge or revert replays changes that were allowed when they were made:
the protection of plant that carries an active assignment, the protection of
port mappings the plugin manages, and the order of splice plan statuses. They
apply again as soon as the operation ends. So when a circuit is assigned in
main to plant that an open branch has already deleted, the merge still deletes
the plant and the circuit shows as broken in main. Sync a branch and review
its deletes before merging it.

Use NetBox 4.7.6 or later if you want to revert merged branches. Before it,
NetBox logs a new cable without its earlier state, so a branch that added one
cannot be reverted, with or without this plugin.

NetBox itself cannot always revert a merged branch that deleted something
other objects refer to. A deleted cable is the common case, with or without
this plugin. Restore such plant by hand, or review the deletes before merging.

!!! warning "Upgrading with open branches"
    Merge or close open branches before upgrading to a version that changes the
    database. A branch provisioned before the upgrade has no table of its own
    for route change authorizations.
