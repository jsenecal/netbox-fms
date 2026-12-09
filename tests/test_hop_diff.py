"""What changed on a broken assignment: its assigned hops against the path's current hops (issue #222)."""

from utilities.testing import disable_warnings

from netbox_fms.assignment import acknowledgeable_assignments
from netbox_fms.choices import AssignmentBrokenReasonChoices
from netbox_fms.hop_diff import broken_assignment_diffs, diff_hops
from netbox_fms.models import FiberCircuitPath, FiberStrand, hops_to_json
from tests.conftest import assign_strand_path, make_strand_path, superuser_client, user_with
from tests.test_broken_circuit_banner import BrokenCircuitRig

HOPS_CHANGED = AssignmentBrokenReasonChoices.HOPS_CHANGED
PATH_LOST = AssignmentBrokenReasonChoices.PATH_LOST
FAULTED = AssignmentBrokenReasonChoices.FAULTED

S1, S2, S3, S7, S9 = (("strand", n) for n in (1, 2, 3, 7, 9))
C4, C5 = ("cable", 4), ("cable", 5)


class TestDiffHops:
    def test_equal_lists_are_all_unchanged(self):
        assert diff_hops([S1, C4, S2], [S1, C4, S2]) == [
            ("unchanged", S1, S1),
            ("unchanged", C4, C4),
            ("unchanged", S2, S2),
        ]

    def test_swapped_hop_is_one_changed_row_pairing_old_and_new(self):
        assert diff_hops([S1, S2, S3], [S1, S9, S3]) == [
            ("unchanged", S1, S1),
            ("changed", S2, S9),
            ("unchanged", S3, S3),
        ]

    def test_inserted_hop_is_added(self):
        assert diff_hops([S1, S2], [S1, S7, S2]) == [
            ("unchanged", S1, S1),
            ("added", None, S7),
            ("unchanged", S2, S2),
        ]

    def test_dropped_hop_is_removed(self):
        assert diff_hops([S1, C4, S2], [S1, S2]) == [
            ("unchanged", S1, S1),
            ("removed", C4, None),
            ("unchanged", S2, S2),
        ]

    def test_lost_path_removes_every_assigned_hop_and_a_new_one_adds_every_hop(self):
        assert diff_hops([S1, S2], []) == [("removed", S1, None), ("removed", S2, None)]
        assert diff_hops([], [S1, S2]) == [("added", None, S1), ("added", None, S2)]

    def test_uneven_replacement_pairs_in_order_then_spills(self):
        assert diff_hops([S1, S2, S3], [S1, C4, C5, S7, S3]) == [
            ("unchanged", S1, S1),
            ("changed", S2, C4),
            ("added", None, C5),
            ("added", None, S7),
            ("unchanged", S3, S3),
        ]
        assert diff_hops([S1, C4, C5, S3], [S1, S9, S3]) == [
            ("unchanged", S1, S1),
            ("changed", C4, S9),
            ("removed", C5, None),
            ("unchanged", S3, S3),
        ]

    def test_same_id_of_another_type_is_a_different_hop(self):
        assert diff_hops([("strand", 4)], [C4]) == [("changed", ("strand", 4), C4)]


GONE = 987654321


class TestBrokenAssignmentDiffs(BrokenCircuitRig):
    def diffs(self, user=None):
        return broken_assignment_diffs(user or self.admin, self.circuit, self.circuit.paths.order_by("position"))

    def break_path(self, assigned):
        return assign_strand_path(
            self.circuit, self.path, is_broken=True, broken_reason=HOPS_CHANGED, assigned_hops=hops_to_json(assigned)
        )

    def test_rows_carry_the_objects_of_both_sides(self):
        assignment = self.break_path([("strand", self.other_strand.pk), ("cable", self.patch.pk)])
        (diff,) = self.diffs()
        assert diff["assignment"] == assignment
        assert diff["has_changes"] is True
        changed, unchanged = diff["rows"]
        assert (changed["status"], changed["assigned"]["object"], changed["current"]["object"]) == (
            "changed",
            self.other_strand,
            self.strand,
        )
        assert (unchanged["status"], unchanged["assigned"]["object"], unchanged["current"]["object"]) == (
            "unchanged",
            self.patch,
            self.patch,
        )

    def test_assigned_hop_that_no_longer_exists_is_deleted_not_hidden(self):
        self.break_path([("strand", self.strand.pk), ("cable", self.patch.pk), ("provider_circuit", GONE)])
        (diff,) = self.diffs()
        removed = diff["rows"][-1]
        assert removed["status"] == "removed" and removed["current"] is None
        assert removed["assigned"] == {
            "kind": "provider_circuit",
            "label": "Provider circuit",
            "id": GONE,
            "object": None,
            "hidden": False,
            "deleted": True,
        }

    def test_hop_the_user_may_not_view_is_hidden_and_not_exposed(self):
        self.break_path([("strand", self.other_strand.pk), ("cable", self.patch.pk)])
        user = user_with("hd-one-strand", [(FiberStrand, ["view"], {"pk": self.other_strand.pk})])
        (diff,) = self.diffs(user)
        changed, unchanged = diff["rows"]
        assert changed["assigned"]["object"] == self.other_strand
        for cell in (changed["current"], unchanged["assigned"], unchanged["current"]):
            assert (cell["object"], cell["hidden"], cell["deleted"]) == (None, True, False)

    def test_blocker_names_why_acknowledging_will_not_clear_an_assignment(self):
        changed = self.break_path([("strand", self.other_strand.pk)])
        lost = assign_strand_path(
            self.circuit,
            make_strand_path(),
            is_broken=True,
            broken_reason=PATH_LOST,
            assigned_hops=hops_to_json([("strand", self.other_strand.pk)]),
        )
        faulted = assign_strand_path(
            self.circuit,
            make_strand_path(self.other_strand, is_defective=True),
            is_broken=True,
            broken_reason=FAULTED,
        )
        diffs = {diff["assignment"].pk: diff for diff in self.diffs()}
        assert {pk: diff["blocker"] for pk, diff in diffs.items()} == {
            changed.pk: None,
            lost.pk: "path_lost",
            faulted.pk: "faulted",
        }
        assert [pk for pk, diff in diffs.items() if diff["blocker"] is None] == list(
            acknowledgeable_assignments(self.circuit).values_list("pk", flat=True)
        )
        assert [row["status"] for row in diffs[lost.pk]["rows"]] == ["removed"]
        assert diffs[faulted.pk]["has_changes"] is False

    def test_only_active_broken_assignments_are_diffed_in_the_order_given(self):
        assign_strand_path(self.circuit, self.other_path)  # healthy
        inactive = self.break_path([("strand", self.other_strand.pk)])
        FiberCircuitPath.objects.filter(pk=inactive.pk).update(active=False)
        assert self.diffs() == []
        FiberCircuitPath.objects.filter(pk=inactive.pk).update(active=True)
        assert [diff["assignment"].pk for diff in self.diffs()] == [inactive.pk]


class TestRouteChangesPanel(BrokenCircuitRig):
    """The circuit page and the assignment page render the diff of a broken assignment."""

    def setUp(self):
        self.assignment = assign_strand_path(
            self.circuit,
            self.path,
            is_broken=True,
            broken_reason=HOPS_CHANGED,
            assigned_hops=hops_to_json([("strand", self.strand.pk), ("cable", GONE)]),
        )
        self.client = superuser_client("hd-ui")

    def page(self, obj):
        with disable_warnings("django.request"):
            response = self.client.get(obj.get_absolute_url())
        assert response.status_code == 200
        return response

    def test_circuit_page_shows_reason_and_marked_hops(self):
        response = self.page(self.circuit)
        assert [diff["assignment"] for diff in response.context["broken_diffs"]] == [self.assignment]
        content = response.content.decode()
        assert "Hops changed" in content
        assert f"#{GONE} (deleted)" in content

    def test_assignment_page_shows_reason_and_marked_hops(self):
        content = self.page(self.assignment).content.decode()
        assert "Hops changed" in content
        assert f"#{GONE} (deleted)" in content

    def test_healthy_circuit_shows_no_route_changes(self):
        FiberCircuitPath.objects.filter(pk=self.assignment.pk).update(is_broken=False, broken_reason="")
        assert self.page(self.circuit).context["broken_diffs"] == []
        assert "Route changes" not in self.page(self.assignment).content.decode()
