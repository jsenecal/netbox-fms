"""Cut positions and the classifier that sends what hangs off a cut cable to one of its pieces (#221)."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from dcim.models import Cable, Device, Location
from django.core.exceptions import ValidationError
from django.test import TestCase

from netbox_fms.models import FiberCable, FiberCableType, FiberFault, SlackLoop
from netbox_fms.repair import insert_slack_loop_into_closure
from netbox_fms.repair_place import (
    Cut,
    Cuts,
    RouteCut,
    classify,
    cut_position,
    device_nodes,
    fault_side,
    length_after,
    move_route_tail,
    route_choices,
    route_cut,
)
from tests.conftest import make_cable_between, make_closure, make_route, make_x_to_y_cable

BOTH = Cuts(a=Cut(mark=Decimal(300), distance_m=Decimal(200)), b=Cut(mark=Decimal(330), distance_m=Decimal(230)))


def _cable(*, start_mark=100, end_mark=900, length=800, length_unit="m", mark_unit="m"):
    """An unsaved FiberCable: positions are arithmetic on its marks and length, no query needed."""
    return FiberCable(
        cable=Cable(length=length, length_unit=length_unit if length is not None else None),
        fiber_cable_type=FiberCableType(mark_unit=mark_unit),
        start_mark=start_mark,
        end_mark=end_mark,
    )


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        ((200, 200), "a"),
        ((300, 300), "section"),  # a point on a cut is on the replaced stretch
        ((315, 315), "section"),
        ((330, 330), "section"),
        ((400, 400), "b"),
        ((100, 300), "a"),  # a range that ends at the cut lies before it
        ((330, 400), "b"),
        ((300, 330), "section"),
        ((250, 310), "straddles"),
        ((310, 400), "straddles"),
        ((None, None), "unknown"),
    ],
)
def test_classify_between_two_cuts(item, expected):
    assert classify(item, BOTH, "mark") == expected


def test_classify_with_one_cut_or_none():
    a_only, b_only = Cuts(a=BOTH.a), Cuts(b=BOTH.b)
    assert [classify((p, p), a_only, "mark") for p in (200, 400)] == ["a", "section"]
    assert [classify((p, p), b_only, "mark") for p in (200, 400)] == ["section", "b"]
    assert classify((250, 310), a_only, "mark") == "straddles"
    assert classify((200, 400), Cuts(), "mark") == "section"


def test_classify_on_the_distance_axis_and_without_a_value_on_the_axis():
    assert classify((210, 210), BOTH, "distance_m") == "section"
    assert classify((240, 240), BOTH, "distance_m") == "b"
    marks_only = Cuts(a=Cut(mark=Decimal(300)), b=Cut(mark=Decimal(330)))
    assert classify((240, 240), marks_only, "distance_m") == "unknown"
    assert classify((240, 240), marks_only, "mark") == "a"


def test_cut_position_converts_both_ways_from_the_start_mark():
    assert cut_position(_cable(), mark=Decimal(300)) == Cut(mark=Decimal(300), distance_m=Decimal(200))
    assert cut_position(_cable(), distance_m=Decimal(200)) == Cut(mark=Decimal(300), distance_m=Decimal(200))
    in_feet = cut_position(_cable(mark_unit="ft", start_mark=0, end_mark=3000), mark=Decimal(1000))
    assert in_feet.distance_m == Decimal("304.8")


def test_cut_position_without_a_start_mark_keeps_only_the_given_axis():
    cable = _cable(start_mark=None)
    assert cut_position(cable, mark=Decimal(300)) == Cut(mark=Decimal(300))
    assert cut_position(cable, distance_m=Decimal(200)) == Cut(distance_m=Decimal(200))


@pytest.mark.parametrize(
    ("given", "fragment"),
    [
        ({"mark": Decimal(300), "distance_m": Decimal(200)}, "not both"),
        ({}, "not both"),
        ({"mark": Decimal(50)}, "outside the cable's marks"),
        ({"distance_m": Decimal(801)}, "past the end"),
        ({"distance_m": Decimal(-1)}, "past the end"),
    ],
)
def test_cut_position_refuses(given, fragment):
    with pytest.raises(ValidationError) as excinfo:
        cut_position(_cable(), **given)
    assert fragment in excinfo.value.messages[0]


def test_piece_lengths_follow_the_cut_in_the_cable_unit():
    cut = Cut(mark=Decimal(300), distance_m=Decimal(200))
    assert cut.length_before("m") == Decimal("200.00")
    assert length_after(_cable(), cut) == Decimal("600.00")
    in_km = _cable(length=Decimal("0.8"), length_unit="km")
    assert (cut.length_before("km"), length_after(in_km, cut)) == (Decimal("0.20"), Decimal("0.60"))
    assert length_after(_cable(length=None), cut) is None
    assert Cut(mark=Decimal(300)).length_before("m") is None
    assert length_after(_cable(), Cut(mark=Decimal(300))) is None


class RouteCutTests(TestCase):
    """A cut divides the cable's route at the leg boundary the new closure sits at (needs netbox-pathways)."""

    @classmethod
    def setUpTestData(cls):
        from netbox_pathways.models import Structure

        make_x_to_y_cable(cls, "RTC")
        cls.segments = make_route(cls.fc.cable, [100, 100, 100])
        cls.pks = [segment.pk for segment in cls.segments]
        made = make_closure("RTCC")
        cls.closure, site = made.closure, made.site
        # Boundary 1 (between segments 1 and 2) is a handhole; boundary 2 sits in a vault inside it.
        cls.handhole = Location.objects.create(name="RTC-HH", slug="rtc-hh", site=site)
        cls.vault = Location.objects.create(name="RTC-V", slug="rtc-v", site=site, parent=cls.handhole)
        structures = [cls.segments[0].pathway.end_structure, cls.segments[1].pathway.end_structure]
        Structure.objects.filter(pk=structures[0].pk).update(location=cls.handhole)
        Structure.objects.filter(pk=structures[1].pk).update(location=cls.vault)
        cls.tail_cable = make_cable_between("RTC-tail", cls.closure, cls.y)

    def place(self, location):
        Device.objects.filter(pk=self.closure.pk).update(location=location)
        self.closure.refresh_from_db()
        return device_nodes(self.closure)

    def test_closure_on_one_boundary_takes_the_segments_past_it(self):
        assert route_cut(self.fc.cable_id, self.place(self.handhole)) == RouteCut(moved=tuple(self.pks[1:]))

    def test_closure_on_no_boundary_or_several_needs_a_choice(self):
        for location, hits in ((None, 0), (self.vault, 2)):
            with self.subTest(location=location), self.assertRaises(ValidationError) as ctx:
                route_cut(self.fc.cable_id, self.place(location))
            assert f"touches {hits} segment boundaries" in ctx.exception.messages[0]

    def test_a_choice_places_the_cut(self):
        nodes = self.place(None)
        cable_id = self.fc.cable_id
        assert route_cut(cable_id, nodes, "boundary:3") == RouteCut()
        assert route_cut(cable_id, nodes, f"inside:{self.pks[1]}") == RouteCut(
            moved=(self.pks[2],), copy_of=self.pks[1]
        )
        values = [value for value, _label in route_choices(cable_id)]
        assert values[:3] == ["boundary:0", f"inside:{self.pks[0]}", "boundary:1"]
        assert values[-1] == "boundary:3"
        for bad in ("boundary:4", "inside:0", "elsewhere"):
            with self.subTest(choice=bad), self.assertRaises(ValidationError):
                route_cut(cable_id, nodes, bad)

    def test_moved_segments_keep_their_rows_and_lashing_and_both_routes_renumber(self):
        from netbox_pathways.models import CableSegment

        other = CableSegment.objects.create(
            cable=make_cable_between("RTC-other", self.x, self.y), pathway=self.segments[2].pathway
        )
        self.segments[2].lashed_with.add(other)
        self.segments[0].delete()  # leaves the original route numbered 2, 3
        move_route_tail(RouteCut(moved=(self.pks[2],), copy_of=self.pks[1]), self.fc.cable_id, self.tail_cable.pk)
        kept = list(CableSegment.objects.route_of(self.fc.cable_id).values_list("pk", "sequence"))
        assert kept == [(self.pks[1], 1)]
        copy, moved = CableSegment.objects.route_of(self.tail_cable.pk)
        assert (copy.sequence, copy.pathway_id, copy.lashed_with.count()) == (1, self.segments[1].pathway_id, 0)
        assert copy.pk not in self.pks
        assert (moved.pk, moved.sequence, list(moved.lashed_with.all())) == (self.pks[2], 2, [other])

    def test_insertion_splits_the_route_and_leaves_a_planned_route_alone(self):
        from netbox_pathways.models import CableSegment, PlannedRoute

        planned = PlannedRoute.objects.create(name="RTC-PR", cable=self.fc.cable)
        loop = SlackLoop.objects.create(fiber_cable=self.fc, site=self.closure.site, start_mark=300, end_mark=330)
        self.place(None)
        with self.assertRaises(ValidationError):
            insert_slack_loop_into_closure(loop, self.closure)
        assert SlackLoop.objects.filter(pk=loop.pk).exists()
        self.place(self.handhole)
        tail = insert_slack_loop_into_closure(loop, self.closure).fiber_cable_b
        assert list(CableSegment.objects.route_of(tail.cable_id).values_list("pk", "sequence")) == [
            (self.pks[1], 1),
            (self.pks[2], 2),
        ]
        assert list(CableSegment.objects.route_of(self.fc.cable_id).values_list("pk", flat=True)) == [self.pks[0]]
        planned.refresh_from_db()
        assert planned.cable_id == self.fc.cable_id

    def test_without_pathways_there_is_no_route_to_cut(self):
        with patch("netbox_fms.pathways_compat.pathways_installed", return_value=False):
            assert route_cut(self.fc.cable_id, frozenset()) is None
            assert route_choices(self.fc.cable_id) == []


class FaultSideTests(TestCase):
    """A fault is placed by its distance, else its mark, else the end device it sits at."""

    def test_first_axis_that_can_be_compared_wins(self):
        marks_only = Cuts(a=Cut(mark=Decimal(300)), b=Cut(mark=Decimal(330)))
        by_mark = FiberFault(distance_from_a=Decimal(10), location_mark=Decimal(600))
        assert fault_side(by_mark, marks_only, 1, 2) == "b"
        assert fault_side(by_mark, BOTH, 1, 2) == "a"
        assert fault_side(FiberFault(located_at_id=2), BOTH, 1, 2) == "b"
        assert fault_side(FiberFault(located_at_id=1), BOTH, 1, 2) == "a"
        assert fault_side(FiberFault(), BOTH, 1, 2) == "unknown"


def test_cut_position_on_a_cable_whose_marks_count_down():
    """The start mark is read at the A end whichever way the marks run, so the distance grows as the mark falls."""
    cable = _cable(start_mark=900, end_mark=100)
    assert cut_position(cable, mark=Decimal(700)) == Cut(mark=Decimal(700), distance_m=Decimal(200))
    assert cut_position(cable, distance_m=Decimal(200)) == Cut(mark=Decimal(700), distance_m=Decimal(200))
    with pytest.raises(ValidationError):
        cut_position(cable, mark=Decimal(950))
    falling = Cuts(a=Cut(mark=Decimal(700)), b=Cut(mark=Decimal(670)))
    assert [classify((m, m), falling, "mark") for m in (800, 685, 300)] == ["a", "section", "b"]
    assert classify((720, 700), falling, "mark") == "a"
