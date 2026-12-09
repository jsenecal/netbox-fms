"""Pure value types of the path graph (#196): route keys, completeness, orientation."""

from types import SimpleNamespace

from netbox_fms.choices import PathCompletenessChoices, PathEndKindChoices
from netbox_fms.path_graph import (
    OPEN_CABLE_END,
    Chain,
    ChainEnd,
    PlantGraph,
    _is_defective,
    fp_node,
    route_key_for,
    rp_node,
)
from netbox_fms.trace import pair_far_rear_port_termination, paired_rear_port_terminations

TERMINATED = ChainEnd(1, PathEndKindChoices.TERMINATED, "")


def test_route_key_is_stable_and_order_sensitive():
    assert route_key_for([3, 7, 9]) == route_key_for([3, 7, 9])
    assert route_key_for([3, 7, 9]) != route_key_for([9, 7, 3])
    assert len(route_key_for([3])) == 64


def test_fault_matches_hops_by_kind_not_by_bare_id():
    """A provider circuit pk equal to a faulted dcim cable pk is not a faulted hop (#198)."""
    plant = PlantGraph(faulted_cables={5}, faulted_strands={9})
    assert not _is_defective(plant, [("provider_circuit", 5), ("provider_circuit", 9)])
    assert _is_defective(plant, [("cable", 5)])
    assert _is_defective(plant, [("strand", 9)])
    assert not _is_defective(plant, [("cable", 9), ("strand", 5)])


def test_completeness_follows_the_end_kinds():
    assert Chain([("cable", 1)], TERMINATED, TERMINATED, [1]).completeness == "terminated_terminated"
    assert Chain([("cable", 1)], TERMINATED, OPEN_CABLE_END, [1]).completeness == "terminated_open"
    assert Chain([("cable", 1)], OPEN_CABLE_END, OPEN_CABLE_END, [1]).completeness == PathCompletenessChoices.OPEN_OPEN


def test_reversed_swaps_ends_and_reverses_hops_and_cables():
    chain = Chain([("strand", 5), ("provider_circuit", 2), ("strand", 6)], TERMINATED, OPEN_CABLE_END, [10, 11])
    back = chain.reversed()
    assert back.hops == [("strand", 6), ("provider_circuit", 2), ("strand", 5)]
    assert back.cable_ids == [11, 10]
    assert (back.end_a, back.end_b) == (OPEN_CABLE_END, TERMINATED)
    assert back.route_key != chain.route_key
    assert chain.strand_ids == [5, 6]


def test_nodes_sort_with_front_ports_before_rear_port_positions():
    assert sorted([rp_node(2, 1), fp_node(9), fp_node(3)]) == [fp_node(3), fp_node(9), rp_node(2, 1)]


def _term(termination_id, connector):
    return SimpleNamespace(termination_id=termination_id, connector=connector)


def test_pairing_keeps_only_pairs_that_hold_from_both_ends():
    a_terms = [_term(1, 1), _term(2, 2)]
    b_terms = [_term(11, 1), _term(12, 2)]
    assert paired_rear_port_terminations(a_terms, b_terms) == [(1, 11), (2, 12)]
    # One connector-less rear port on A facing two on B: no pair holds both ways.
    assert paired_rear_port_terminations([_term(1, None)], [_term(11, None), _term(12, None)]) == []
    # Single-RP mixed connector cable: one way to align, so it pairs.
    assert paired_rear_port_terminations([_term(1, 1)], [_term(11, None)]) == [(1, 11)]


def test_unmatched_connector_on_a_multi_rear_port_cable_does_not_cross():
    """Near connector has no far match and an end carries two rear ports: refuse to guess."""
    near_terms = [_term(1, 1), _term(2, 2)]
    assert pair_far_rear_port_termination(1, near_terms, [_term(11, 3)]) is None


def test_reversed_keeps_the_via_cables():
    """A via cable is named by its own ends, so it reads the same whichever way the path runs (#241)."""
    chain = Chain([("strand", 1), ("cable", 2)], OPEN_CABLE_END, OPEN_CABLE_END, [10, 2], via=[(7, 70, 71)])
    assert chain.reversed().via == [(7, 70, 71)]
    assert Chain([("strand", 1)], OPEN_CABLE_END, OPEN_CABLE_END, [10]).via == []
